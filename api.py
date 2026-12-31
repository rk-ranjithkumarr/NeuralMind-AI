from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..agents import AgentContext, TaskStatus, master_orchestrator as orchestrator, task_registry
from ..agents.memory_agent import add_memory, delete_memory, list_memories
from ..config import settings
from ..db import connect, get_setting, set_setting
from ..services.code_runner import analyze_python_code, run_isolated_python
from ..services.data_analysis import (
    delete_dataset,
    get_dataset,
    ingest_dataset,
    list_datasets,
)
from ..services.documents import (
    compute_sha256,
    delete_document,
    find_duplicate_document,
    get_document,
    ingest_document,
    list_documents,
    reindex_document,
    retrieve,
)
from ..services.llm import (
    ProviderUnavailable,
    answer,
    check_health,
    is_provider_ready,
    resolve_provider_config,
)
from ..services.vector_store import vector_store

router = APIRouter(prefix="/api")

DEFAULT_THEME: dict[str, Any] = {
    "preset": "graphite-copper",
    "mode": "dark",
    "custom": {
        "accent": "#d98a4c",
        "bg": "#0e1116",
        "surface": "#151a22",
        "text": "#eef1f6",
        "border": "#273040",
    },
}

DEFAULT_USER_SETTINGS: dict[str, Any] = {
    "model": settings.openai_model,
    "temperature": 0.4,
    "max_tokens": 1400,
    "api_base_url": settings.openai_base_url,
    "rag_chunk_size": settings.default_chunk_size,
    "rag_chunk_overlap": settings.default_chunk_overlap,
    "rag_top_k": settings.default_top_k,
    "rag_min_score": settings.default_min_score,
    "rag_hybrid_alpha": settings.default_hybrid_alpha,
    "use_project_memory": True,
    "agent_timeout_s": settings.agent_timeout_s,
    "theme": DEFAULT_THEME,
}


def _merged_settings() -> dict[str, Any]:
    saved = get_setting("app_settings", {}) or {}
    merged = {**DEFAULT_USER_SETTINGS, **saved}
    saved_theme = saved.get("theme") if isinstance(saved.get("theme"), dict) else {}
    merged["theme"] = {
        **DEFAULT_THEME,
        **saved_theme,
        "custom": {**DEFAULT_THEME["custom"], **(saved_theme.get("custom") or {})},
    }
    return merged


def ensure_conversation(cid: str | None = None, title: str = "New conversation") -> str:
    cid = cid or str(uuid.uuid4())
    with connect() as c:
        exists = c.execute("SELECT id FROM conversations WHERE id=?", (cid,)).fetchone()
        if not exists:
            c.execute(
                "INSERT INTO conversations(id, title, updated_at) VALUES(?, ?, CURRENT_TIMESTAMP)",
                (cid, title[:120] or "New conversation"),
            )
    return cid


def _build_ctx(req: "ChatRequest", cid: str, task_id: str | None = None) -> AgentContext:
    cfg = _merged_settings()
    tid = task_id or str(uuid.uuid4())
    cancel_ev = task_registry.register(tid)
    return AgentContext(
        task_id=tid,
        conversation_id=cid,
        user_query=req.message,
        mode=req.mode,
        model=req.model or cfg["model"],
        temperature=req.temperature,
        max_tokens=req.max_tokens,
        use_documents=req.use_documents,
        use_project_memory=req.use_project_memory if req.use_project_memory is not None else bool(cfg["use_project_memory"]),
        selected_document_ids=req.document_ids,
        selected_dataset_id=req.dataset_id,
        code_input=req.code_input,
        cancel_event=cancel_ev,
    )


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=24000)
    mode: str = Field(default="auto")
    model: str | None = None
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)
    max_tokens: int = Field(default=1400, ge=64, le=4096)
    use_documents: bool = True
    use_project_memory: bool | None = None
    document_ids: list[str] = Field(default_factory=list)
    dataset_id: str | None = None
    code_input: str = ""


class ConversationCreate(BaseModel):
    title: str = Field(default="New conversation", max_length=120)


class ConversationRename(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class DocumentSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None
    document_ids: list[str] | None = None
    file_types: list[str] | None = None
    include_global: bool = True
    limit: int = Field(default=6, ge=1, le=25)
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)
    hybrid_alpha: float | None = Field(default=None, ge=0.0, le=1.0)


class ReindexRequest(BaseModel):
    chunk_size: int = Field(default=850, ge=150, le=4000)
    chunk_overlap: int = Field(default=120, ge=0, le=1500)


class DatasetAnalyzeRequest(BaseModel):
    question: str = Field(default="Provide key insights, trends, anomalies, and recommendations from this dataset.", max_length=4000)
    include_llm: bool = True
    model: str | None = None


class CodeAnalyzeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=40000)
    test_code: str = Field(default="", max_length=20000)
    action: str = Field(default="review")  # review | explain | optimize | tests | static
    run_sandbox: bool = False
    include_llm: bool = True
    model: str | None = None


class MemoryCreateRequest(BaseModel):
    memory_key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=2000)
    scope: str = Field(default="project")
    conversation_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    pinned: bool = False


class SettingsUpdate(BaseModel):
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=64, le=4096)
    api_base_url: str | None = None
    rag_chunk_size: int | None = Field(default=None, ge=150, le=4000)
    rag_chunk_overlap: int | None = Field(default=None, ge=0, le=1500)
    rag_top_k: int | None = Field(default=None, ge=1, le=20)
    rag_min_score: float | None = Field(default=None, ge=0.0, le=1.0)
    rag_hybrid_alpha: float | None = Field(default=None, ge=0.0, le=1.0)
    use_project_memory: bool | None = None
    agent_timeout_s: float | None = Field(default=None, ge=5.0, le=180.0)
    theme: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Status & Provider Health
# ---------------------------------------------------------------------------

@router.get("/status")
def status():
    cfg = resolve_provider_config()
    ready = is_provider_ready()
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "provider_configured": ready,
        "mode": "connected" if ready else "demo",
        "model": cfg["model"],
        "api_base_url": cfg["base_url"] or "",
        "key_hint": settings.masked_key_hint(),
        "embedding_model": settings.embedding_model,
        "max_upload_mb": settings.max_upload_mb,
        "agents_count": len(orchestrator.all_agent_metadata()),
    }


@router.post("/health/provider")
def provider_health():
    return check_health()


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

@router.get("/conversations")
def conversations(q: str = Query(default="", max_length=200)):
    sql = """
        SELECT c.id, c.title, c.summary, c.updated_at, c.created_at,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS message_count,
               (SELECT COUNT(*) FROM documents d WHERE d.conversation_id=c.id) AS document_count
        FROM conversations c
    """
    params: list[Any] = []
    if q.strip():
        like = f"%{q.strip().lower()}%"
        sql += """
            WHERE lower(c.title) LIKE ?
               OR EXISTS (SELECT 1 FROM messages m2 WHERE m2.conversation_id=c.id AND lower(m2.content) LIKE ?)
        """
        params.extend([like, like])
    sql += " ORDER BY COALESCE(c.updated_at, c.created_at) DESC, c.created_at DESC"
    with connect() as c:
        rows = c.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.post("/conversations")
def new_conversation(body: ConversationCreate | None = None):
    title = body.title if body else "New conversation"
    cid = ensure_conversation(title=title)
    return {"id": cid, "title": title}


@router.patch("/conversations/{cid}")
def rename_conversation(cid: str, body: ConversationRename):
    with connect() as c:
        cur = c.execute(
            "UPDATE conversations SET title=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (body.title.strip(), cid),
        )
        if cur.rowcount == 0:
            raise HTTPException(404, "Conversation not found.")
    return {"id": cid, "title": body.title.strip()}


@router.post("/conversations/{cid}/clear")
def clear_conversation(cid: str):
    with connect() as c:
        exists = c.execute("SELECT id FROM conversations WHERE id=?", (cid,)).fetchone()
        if not exists:
            raise HTTPException(404, "Conversation not found.")
        c.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM memory_items WHERE scope='conversation' AND conversation_id=?", (cid,))
        c.execute(
            "UPDATE conversations SET title='New conversation', summary='', updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (cid,),
        )
    return {"cleared": True, "conversation_id": cid}


@router.get("/conversations/{cid}/export")
def export_conversation(cid: str, format: str = Query(default="markdown", pattern="^(markdown|json)$")):
    with connect() as c:
        conv = c.execute("SELECT id, title, summary, created_at, updated_at FROM conversations WHERE id=?", (cid,)).fetchone()
        if not conv:
            raise HTTPException(404, "Conversation not found.")
        msgs = c.execute(
            "SELECT role, content, metadata_json, created_at FROM messages WHERE conversation_id=? ORDER BY id",
            (cid,),
        ).fetchall()

    parsed_msgs = []
    for m in msgs:
        meta = {}
        try:
            meta = json.loads(m["metadata_json"] or "{}")
        except Exception:
            pass
        parsed_msgs.append({"role": m["role"], "content": m["content"], "created_at": m["created_at"], "metadata": meta})

    if format == "json":
        return {"conversation": dict(conv), "messages": parsed_msgs}

    lines = [f"# {conv['title']}", f"- Conversation ID: `{conv['id']}`", f"- Created: {conv['created_at']}", ""]
    if conv["summary"]:
        lines.extend(["## Context Summary", conv["summary"], ""])
    for m in parsed_msgs:
        speaker = "User" if m["role"] == "user" else "NeuralMind AI"
        lines.append(f"### {speaker} ({m['created_at']})")
        lines.append(m["content"])
        ver = (m["metadata"] or {}).get("verification")
        if ver:
            lines.append(f"\n> Verification: **{ver.get('verdict')}** ({ver.get('score')}/100) — {ver.get('summary')}")
        lines.append("")
    return PlainTextResponse("\n".join(lines), media_type="text/markdown")


@router.get("/conversations/{cid}/messages")
def get_messages(cid: str):
    with connect() as c:
        rows = c.execute(
            "SELECT id, role, content, metadata_json, created_at FROM messages WHERE conversation_id=? ORDER BY id",
            (cid,),
        ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except Exception:
            item["metadata"] = {}
        out.append(item)
    return out


@router.delete("/conversations/{cid}")
def delete_conversation(cid: str):
    with connect() as c:
        docrows = c.execute("SELECT stored_path FROM documents WHERE conversation_id=?", (cid,)).fetchall()
        dsrows = c.execute("SELECT stored_path FROM datasets WHERE conversation_id=?", (cid,)).fetchall()
        c.execute("DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE conversation_id=?)", (cid,))
        c.execute("DELETE FROM documents WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM datasets WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM memory_items WHERE scope='conversation' AND conversation_id=?", (cid,))
        c.execute("DELETE FROM execution_plans WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM agent_runs WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
        c.execute("DELETE FROM conversations WHERE id=?", (cid,))
    for row in docrows:
        Path(row["stored_path"]).unlink(missing_ok=True)
    for row in dsrows:
        Path(row["stored_path"]).unlink(missing_ok=True)
    vector_store.invalidate()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Multi-Agent Chat & Orchestration
# ---------------------------------------------------------------------------

def _run_sync_chat(req: ChatRequest, cid: str) -> dict[str, Any]:
    task_id = str(uuid.uuid4())
    ctx = _build_ctx(req, cid, task_id=task_id)
    try:
        res = orchestrator.run(ctx, input_summary=req.message[:250])
    finally:
        task_registry.unregister(task_id)

    if res.status == TaskStatus.FAILED:
        err = res.error or "Orchestration failed."
        if "not configured" in err.lower() or "provider" in err.lower():
            raise HTTPException(503, err)
        raise HTTPException(502, err)
    if res.status == TaskStatus.CANCELLED:
        raise HTTPException(499, res.error or "Task cancelled.")

    metadata = {
        "task_id": task_id,
        "plan": res.structured_data.get("plan"),
        "agent_runs": res.structured_data.get("agent_runs", []),
        "verification": res.structured_data.get("verification"),
        "evidence_breakdown": res.structured_data.get("evidence_breakdown"),
        "sources": res.sources,
        "charts": res.charts,
        "latency_ms": res.structured_data.get("latency_ms", res.duration_ms),
        "token_usage": {
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "total_tokens": res.total_tokens,
        },
    }

    with connect() as c:
        c.execute("INSERT INTO messages(conversation_id, role, content) VALUES(?,?,?)", (cid, "user", req.message))
        c.execute(
            "INSERT INTO messages(conversation_id, role, content, metadata_json) VALUES(?,?,?,?)",
            (cid, "assistant", res.output_text, json.dumps(metadata)),
        )
        c.execute(
            "UPDATE conversations SET title=CASE WHEN title='New conversation' THEN ? ELSE title END, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (req.message[:52], cid),
        )

    return {
        "conversation_id": cid,
        "content": res.output_text,
        "prompt_tokens": res.prompt_tokens,
        "completion_tokens": res.completion_tokens,
        "total_tokens": res.total_tokens,
        **metadata,
    }


@router.post("/chat")
def chat(req: ChatRequest):
    cid = ensure_conversation(req.conversation_id)
    return _run_sync_chat(req, cid)


@router.post("/conversations/{cid}/regenerate")
def regenerate_last_response(cid: str, model: str | None = None):
    with connect() as c:
        msgs = c.execute(
            "SELECT id, role, content, metadata_json, created_at FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 4",
            (cid,),
        ).fetchall()
        if not msgs:
            raise HTTPException(400, "No messages found in conversation to regenerate.")
        last_user = next((m for m in msgs if m["role"] == "user"), None)
        if not last_user:
            raise HTTPException(400, "No user prompt found to regenerate.")
        backup_rows = [
            dict(r)
            for r in c.execute(
                "SELECT role, content, metadata_json, created_at FROM messages WHERE conversation_id=? AND id>=? ORDER BY id ASC",
                (cid, last_user["id"]),
            ).fetchall()
        ]
        # Remove trailing turn temporarily so memory_agent sees prior history only; restore if regeneration fails
        c.execute("DELETE FROM messages WHERE conversation_id=? AND id>=?", (cid, last_user["id"]))

    cfg = _merged_settings()
    req = ChatRequest(
        conversation_id=cid,
        message=last_user["content"],
        model=model or cfg["model"],
        temperature=float(cfg["temperature"]),
        max_tokens=int(cfg["max_tokens"]),
    )
    try:
        return _run_sync_chat(req, cid)
    except Exception:
        with connect() as c:
            for row in backup_rows:
                c.execute(
                    "INSERT INTO messages(conversation_id, role, content, metadata_json, created_at) VALUES(?,?,?,?,?)",
                    (cid, row["role"], row["content"], row["metadata_json"], row["created_at"]),
                )
        raise


@router.post("/chat/orchestrate")
def chat_orchestrate(req: ChatRequest):
    cid = ensure_conversation(req.conversation_id)
    ctx = _build_ctx(req, cid)

    def event_stream():
        for ev_type, payload in orchestrator.stream_orchestrate(ctx):
            yield f"event: {ev_type}\ndata: {json.dumps(payload)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/stream")
def chat_stream(req: ChatRequest, request: Request):
    cid = ensure_conversation(req.conversation_id)
    accept = (request.headers.get("accept") or "").lower()
    ctx = _build_ctx(req, cid)

    if "text/event-stream" in accept:
        def sse_gen():
            for ev_type, payload in orchestrator.stream_orchestrate(ctx):
                yield f"event: {ev_type}\ndata: {json.dumps(payload)}\n\n"
        return StreamingResponse(sse_gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    def text_gen():
        for ev_type, payload in orchestrator.stream_orchestrate(ctx):
            if ev_type == "token":
                yield payload["delta"]
            elif ev_type == "error":
                yield "\n\n[NeuralMind error] " + payload.get("message", "Execution failed.")

    return StreamingResponse(text_gen(), media_type="text/plain")


# ---------------------------------------------------------------------------
# Agent Control Center & Task Management
# ---------------------------------------------------------------------------

@router.get("/agents")
def list_agents():
    specs = orchestrator.all_agent_metadata()
    with connect() as c:
        stats_rows = c.execute(
            """
            SELECT agent_name,
                   COUNT(*) AS total_runs,
                   SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed,
                   SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN status='CANCELLED' THEN 1 ELSE 0 END) AS cancelled,
                   SUM(CASE WHEN status='RUNNING' THEN 1 ELSE 0 END) AS running,
                   ROUND(AVG(CASE WHEN duration_ms > 0 THEN duration_ms END), 1) AS avg_duration_ms,
                   COALESCE(SUM(total_tokens), 0) AS total_tokens,
                   MAX(started_at) AS last_run_at
            FROM agent_runs
            GROUP BY agent_name
            """
        ).fetchall()
    by_name = {r["agent_name"]: dict(r) for r in stats_rows}
    out = []
    for sp in specs:
        st = by_name.get(sp["name"], {})
        running = int(st.get("running") or 0)
        out.append(
            {
                **sp,
                "live_status": "RUNNING" if running > 0 else "IDLE",
                "total_runs": int(st.get("total_runs") or 0),
                "completed": int(st.get("completed") or 0),
                "failed": int(st.get("failed") or 0),
                "cancelled": int(st.get("cancelled") or 0),
                "running": running,
                "avg_duration_ms": float(st.get("avg_duration_ms") or 0.0),
                "total_tokens": int(st.get("total_tokens") or 0),
                "last_run_at": st.get("last_run_at"),
            }
        )
    return out


@router.get("/agents/runs")
def list_agent_runs(
    agent_name: str = Query(default=""),
    status: str = Query(default=""),
    conversation_id: str = Query(default=""),
    limit: int = Query(default=60, ge=1, le=200),
):
    sql = """
        SELECT id, task_id, conversation_id, agent_name, role, status,
               input_summary, output_summary, confidence, error_message,
               duration_ms, total_tokens, started_at, completed_at
        FROM agent_runs WHERE 1=1
    """
    params: list[Any] = []
    if agent_name.strip():
        sql += " AND agent_name=?"
        params.append(agent_name.strip())
    if status.strip():
        sql += " AND status=?"
        params.append(status.strip().upper())
    if conversation_id.strip():
        sql += " AND conversation_id=?"
        params.append(conversation_id.strip())
    sql += " ORDER BY started_at DESC, rowid DESC LIMIT ?"
    params.append(limit)
    with connect() as c:
        rows = c.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.get("/agents/runs/{task_id}/logs")
def get_task_logs(task_id: str):
    with connect() as c:
        logs = c.execute(
            "SELECT id, task_id, run_id, agent_name, level, message, created_at FROM agent_logs WHERE task_id=? ORDER BY id ASC",
            (task_id,),
        ).fetchall()
        plan = c.execute(
            "SELECT id, objective, steps_json, status, replanned_count, created_at FROM execution_plans WHERE task_id=? ORDER BY created_at DESC LIMIT 1",
            (task_id,),
        ).fetchone()
    plan_data = None
    if plan:
        plan_data = dict(plan)
        try:
            plan_data["plan"] = json.loads(plan_data.pop("steps_json") or "{}")
        except Exception:
            plan_data["plan"] = {}
    return {"task_id": task_id, "plan": plan_data, "logs": [dict(r) for r in logs]}


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    ok = task_registry.cancel(task_id)
    return {"task_id": task_id, "cancelled": ok}


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: str):
    with connect() as c:
        run_row = c.execute(
            "SELECT conversation_id, input_summary FROM agent_runs WHERE task_id=? AND agent_name='orchestrator_agent' ORDER BY started_at DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if not run_row:
            run_row = c.execute(
                "SELECT conversation_id, input_summary FROM agent_runs WHERE task_id=? ORDER BY started_at ASC LIMIT 1",
                (task_id,),
            ).fetchone()
    if not run_row or not run_row["input_summary"]:
        raise HTTPException(404, "Original task prompt not found for retry.")
    cid = ensure_conversation(run_row["conversation_id"])
    cfg = _merged_settings()
    req = ChatRequest(
        conversation_id=cid,
        message=run_row["input_summary"],
        model=cfg["model"],
        temperature=float(cfg["temperature"]),
        max_tokens=int(cfg["max_tokens"]),
    )
    return _run_sync_chat(req, cid)


# ---------------------------------------------------------------------------
# Knowledge Management & Hybrid RAG
# ---------------------------------------------------------------------------

@router.post("/documents")
async def upload_document(
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    scope: str = Form(default="conversation"),
    chunk_size: int | None = Form(default=None),
    chunk_overlap: int | None = Form(default=None),
):
    scope_clean = "global" if scope == "global" else "conversation"
    cid = None if scope_clean == "global" else ensure_conversation(conversation_id)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf", ".txt", ".md", ".docx"}:
        raise HTTPException(400, "Only PDF, TXT, MD, and DOCX files are supported.")
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {settings.max_upload_mb} MB limit.")

    sha256_hash = compute_sha256(data)
    dup = find_duplicate_document(sha256_hash, cid, scope_clean)
    if dup:
        return {
            "document_id": dup["id"],
            "filename": dup["filename"],
            "chunks_indexed": dup["chunk_count"],
            "page_count": dup["page_count"],
            "summary": dup["summary"],
            "conversation_id": cid,
            "scope": scope_clean,
            "duplicate": True,
        }

    doc_id = str(uuid.uuid4())
    safe_name = Path(file.filename or "document").name
    target = settings.upload_dir / f"{doc_id}{suffix}"
    target.write_bytes(data)
    try:
        info = ingest_document(
            doc_id=doc_id,
            filename=safe_name,
            stored_path=target,
            file_size=len(data),
            sha256_hash=sha256_hash,
            conversation_id=cid,
            scope=scope_clean,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(422, f"Could not process document: {exc}")

    return {**info, "conversation_id": cid, "duplicate": False}


@router.get("/documents")
def get_documents(
    conversation_id: str | None = Query(default=None),
    q: str = Query(default=""),
    file_type: str = Query(default=""),
    scope: str = Query(default=""),
):
    return list_documents(conversation_id=conversation_id, query=q, file_type=file_type, scope=scope)


@router.get("/documents/{doc_id}")
def get_document_detail(doc_id: str):
    doc = get_document(doc_id)
    if not doc:
        raise HTTPException(404, "Document not found.")
    return doc


@router.post("/documents/{doc_id}/reindex")
def reindex_doc(doc_id: str, body: ReindexRequest | None = None):
    cfg = _merged_settings()
    cs = body.chunk_size if body else int(cfg["rag_chunk_size"])
    co = body.chunk_overlap if body else int(cfg["rag_chunk_overlap"])
    try:
        return reindex_document(doc_id, chunk_size=cs, chunk_overlap=co)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        raise HTTPException(422, f"Re-indexing failed: {exc}")


@router.post("/documents/search")
def search_documents(req: DocumentSearchRequest):
    hits = retrieve(
        question=req.query,
        limit=req.limit,
        conversation_id=req.conversation_id,
        document_ids=req.document_ids,
        file_types=req.file_types,
        include_global=req.include_global,
        min_score=req.min_score,
        hybrid_alpha=req.hybrid_alpha,
    )
    return {"query": req.query, "count": len(hits), "results": hits}


@router.delete("/documents/{doc_id}")
def remove_document(doc_id: str):
    if not delete_document(doc_id):
        raise HTTPException(404, "Document not found.")
    return {"deleted": True, "document_id": doc_id}


# ---------------------------------------------------------------------------
# Data Analysis Studio
# ---------------------------------------------------------------------------

@router.post("/datasets")
async def upload_dataset(file: UploadFile = File(...), conversation_id: str | None = Form(default=None)):
    cid = ensure_conversation(conversation_id) if conversation_id else None
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".csv", ".tsv", ".xlsx"}:
        raise HTTPException(400, "Only CSV, TSV, and XLSX datasets are supported.")
    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"Dataset exceeds {settings.max_upload_mb} MB limit.")
    try:
        return ingest_dataset(file.filename or f"dataset{suffix}", data, conversation_id=cid)
    except Exception as exc:
        raise HTTPException(422, f"Could not analyze dataset: {exc}")


@router.get("/datasets")
def get_datasets(conversation_id: str | None = Query(default=None)):
    return list_datasets(conversation_id=conversation_id)


@router.get("/datasets/{dataset_id}")
def get_dataset_detail(dataset_id: str):
    ds = get_dataset(dataset_id)
    if not ds:
        raise HTTPException(404, "Dataset not found.")
    return ds


@router.post("/datasets/{dataset_id}/analyze")
def analyze_dataset_question(dataset_id: str, req: DatasetAnalyzeRequest):
    ds = get_dataset(dataset_id)
    if not ds:
        raise HTTPException(404, "Dataset not found.")
    cid = ds.get("conversation_id") or ensure_conversation()
    task_id = str(uuid.uuid4())
    ctx = AgentContext(
        task_id=task_id,
        conversation_id=cid,
        user_query=req.question,
        mode="data" if (req.include_llm and is_provider_ready()) else "auto",
        model=req.model or _merged_settings()["model"],
        selected_dataset_id=dataset_id,
    )
    res = orchestrator.data_agent.run(ctx, input_summary=f"Analyze {ds['filename']}")
    if res.status == TaskStatus.FAILED:
        raise HTTPException(502, res.error or "Dataset analysis failed.")
    return {
        "task_id": task_id,
        "dataset_id": dataset_id,
        "filename": ds["filename"],
        "llm_enhanced": bool(req.include_llm and is_provider_ready()),
        "analysis": res.output_text,
        "profile": res.structured_data.get("profile"),
        "charts": res.charts,
        "duration_ms": res.duration_ms,
    }


@router.delete("/datasets/{dataset_id}")
def remove_dataset(dataset_id: str):
    if not delete_dataset(dataset_id):
        raise HTTPException(404, "Dataset not found.")
    return {"deleted": True, "dataset_id": dataset_id}


# ---------------------------------------------------------------------------
# Coding Workspace (AST Static Analysis + Isolated Sandbox + LLM Review)
# ---------------------------------------------------------------------------

@router.post("/code/analyze")
def analyze_code(req: CodeAnalyzeRequest):
    task_id = str(uuid.uuid4())
    action_prompts = {
        "review": "Perform a concise senior engineering code review. Address bugs, edge cases, security smells, and improvements.",
        "explain": "Explain clearly what this code does step-by-step, including inputs, outputs, and complexity.",
        "optimize": "Suggest concrete algorithmic and clean-code optimizations with improved Python code.",
        "tests": "Write comprehensive pytest unit tests covering normal cases, edge cases, and invalid inputs.",
    }
    instruction = action_prompts.get(req.action, action_prompts["review"])
    ctx = AgentContext(
        task_id=task_id,
        conversation_id="coding-studio",
        user_query=f"Coding Studio ({req.action}): {instruction}",
        mode="coding",
        model=req.model or _merged_settings()["model"],
        temperature=0.2,
        max_tokens=1400,
        code_input=req.code,
    )
    want_llm = bool(req.include_llm and req.action != "static" and is_provider_ready())
    # Run CodingAgent deterministic AST + optional LLM review
    res = orchestrator.coding_agent.run(
        ctx,
        input_summary=f"Coding Studio ({req.action})",
        prepare_only=not want_llm,
    )
    static_reports = res.structured_data.get("static_reports") or []
    static_report = static_reports[0] if static_reports else analyze_python_code(req.code)

    sandbox_result = None
    if req.run_sandbox:
        sandbox_result = run_isolated_python(req.code, test_code=req.test_code, timeout_s=5.0)

    llm_review = ""
    llm_error = ""
    if want_llm:
        if res.status == TaskStatus.COMPLETED:
            llm_review = res.output_text
        elif res.error:
            llm_error = res.error

    return {
        "task_id": task_id,
        "action": req.action,
        "static_analysis": static_report,
        "sandbox_execution": sandbox_result,
        "llm_review": llm_review,
        "llm_error": llm_error,
        "llm_available": is_provider_ready(),
        "token_usage": {
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "total_tokens": res.total_tokens,
        },
        "duration_ms": res.duration_ms,
    }


# ---------------------------------------------------------------------------
# Memory & Context Controls
# ---------------------------------------------------------------------------

@router.get("/memory")
def get_memories(
    scope: str | None = Query(default=None),
    conversation_id: str | None = Query(default=None),
    q: str = Query(default=""),
):
    return list_memories(scope=scope, conversation_id=conversation_id, query=q)


@router.post("/memory")
def create_memory(req: MemoryCreateRequest):
    try:
        return add_memory(
            memory_key=req.memory_key,
            content=req.content,
            scope=req.scope,
            conversation_id=req.conversation_id,
            tags=req.tags,
            pinned=req.pinned,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/memory/{memory_id}")
def remove_memory(memory_id: str):
    if not delete_memory(memory_id):
        raise HTTPException(404, "Memory item not found.")
    return {"deleted": True, "memory_id": memory_id}


# ---------------------------------------------------------------------------
# Intelligence Dashboard Metrics & Persistent Settings / Themes
# ---------------------------------------------------------------------------

@router.get("/metrics")
def metrics():
    with connect() as c:
        messages = c.execute("SELECT COUNT(*) n FROM messages").fetchone()["n"]
        docs = c.execute("SELECT COUNT(*) n FROM documents").fetchone()["n"]
        convs = c.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"]
        datasets = c.execute("SELECT COUNT(*) n FROM datasets").fetchone()["n"]
        memories = c.execute("SELECT COUNT(*) n FROM memory_items").fetchone()["n"]
        run_agg = c.execute(
            """
            SELECT COUNT(*) AS total_tasks,
                   SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed_tasks,
                   SUM(CASE WHEN status='FAILED' THEN 1 ELSE 0 END) AS failed_tasks,
                   SUM(CASE WHEN status='CANCELLED' THEN 1 ELSE 0 END) AS cancelled_tasks,
                   SUM(CASE WHEN status='RUNNING' THEN 1 ELSE 0 END) AS running_tasks,
                   ROUND(AVG(CASE WHEN duration_ms > 0 THEN duration_ms END), 1) AS avg_duration_ms,
                   COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                   COALESCE(SUM(total_tokens), 0) AS total_tokens
            FROM agent_runs
            """
        ).fetchone()

    agent_breakdown = list_agents()
    return {
        "messages": messages,
        "documents": docs,
        "conversations": convs,
        "datasets": datasets,
        "memories": memories,
        "total_tasks": int(run_agg["total_tasks"] or 0),
        "completed_tasks": int(run_agg["completed_tasks"] or 0),
        "failed_tasks": int(run_agg["failed_tasks"] or 0),
        "cancelled_tasks": int(run_agg["cancelled_tasks"] or 0),
        "running_tasks": int(run_agg["running_tasks"] or 0),
        "avg_duration_ms": float(run_agg["avg_duration_ms"] or 0.0),
        "prompt_tokens": int(run_agg["prompt_tokens"] or 0),
        "completion_tokens": int(run_agg["completion_tokens"] or 0),
        "total_tokens": int(run_agg["total_tokens"] or 0),
        "provider_configured": is_provider_ready(),
        "model": resolve_provider_config()["model"],
        "agents": agent_breakdown,
    }


@router.get("/settings")
def get_user_settings():
    return _merged_settings()


@router.put("/settings")
def update_user_settings(body: SettingsUpdate):
    current = _merged_settings()
    patch = body.model_dump(exclude_none=True)
    if "theme" in patch and isinstance(patch["theme"], dict):
        merged_theme = {
            **current.get("theme", DEFAULT_THEME),
            **patch["theme"],
            "custom": {
                **current.get("theme", DEFAULT_THEME).get("custom", DEFAULT_THEME["custom"]),
                **(patch["theme"].get("custom") or {}),
            },
        }
        patch["theme"] = merged_theme
    current.update(patch)
    set_setting("app_settings", current)
    return current


@router.post("/settings/reset-theme")
def reset_theme():
    current = _merged_settings()
    current["theme"] = DEFAULT_THEME
    set_setting("app_settings", current)
    return current
