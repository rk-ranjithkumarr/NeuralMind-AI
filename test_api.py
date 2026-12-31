from __future__ import annotations

import json
from fastapi.testclient import TestClient
from app.main import app
import app.agents.orchestrator as orch_mod
import app.agents.planning_agent as plan_mod
import app.agents.coding_agent as code_mod
import app.agents.verification_agent as ver_mod
import app.services.documents as doc_svc
import app.routes.api as api_mod

client = TestClient(app)


def test_status():
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["app"] == "NeuralMind AI"
    assert body["agents_count"] == 8


def test_conversation_lifecycle_and_export():
    r = client.post("/api/conversations", json={"title": "Audit Thread"})
    assert r.status_code == 200
    cid = r.json()["id"]
    assert client.get(f"/api/conversations/{cid}/messages").json() == []

    ren = client.patch(f"/api/conversations/{cid}", json={"title": "Renamed Thread"})
    assert ren.status_code == 200
    assert ren.json()["title"] == "Renamed Thread"

    search = client.get("/api/conversations?q=Renamed")
    assert search.status_code == 200
    assert any(c["id"] == cid for c in search.json())

    exp = client.get(f"/api/conversations/{cid}/export?format=markdown")
    assert exp.status_code == 200
    assert "Renamed Thread" in exp.text

    clr = client.post(f"/api/conversations/{cid}/clear")
    assert clr.status_code == 200

    dele = client.delete(f"/api/conversations/{cid}")
    assert dele.status_code == 200


def test_reject_unsupported_file():
    r = client.post("/api/documents", files={"file": ("test.exe", b"bad", "application/octet-stream")})
    assert r.status_code == 400


def test_document_upload_search_reindex_and_delete(monkeypatch):
    monkeypatch.setattr(doc_svc, "embed", lambda texts: [[1.0, 0.0, 0.0, 0.0] for _ in texts])

    up = client.post(
        "/api/documents",
        files={"file": ("notes.txt", b"# Intro\nNeuralMind uses hybrid BM25 and vector retrieval.", "text/plain")},
        data={"scope": "global"},
    )
    assert up.status_code == 200
    doc_id = up.json()["document_id"]
    assert up.json()["chunks_indexed"] >= 1

    # Duplicate upload detection
    dup = client.post(
        "/api/documents",
        files={"file": ("notes.txt", b"# Intro\nNeuralMind uses hybrid BM25 and vector retrieval.", "text/plain")},
        data={"scope": "global"},
    )
    assert dup.status_code == 200
    assert dup.json()["duplicate"] is True

    # Search
    sr = client.post("/api/documents/search", json={"query": "hybrid vector retrieval", "min_score": 0.1})
    assert sr.status_code == 200
    assert sr.json()["count"] >= 1

    # Detail & Re-index
    assert client.get(f"/api/documents/{doc_id}").status_code == 200
    reidx = client.post(f"/api/documents/{doc_id}/reindex", json={"chunk_size": 300, "chunk_overlap": 40})
    assert reidx.status_code == 200

    # Delete
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert client.get(f"/api/documents/{doc_id}").status_code == 404


def test_settings_theme_persistence_and_reset():
    put_r = client.put(
        "/api/settings",
        json={
            "model": "gpt-4o",
            "temperature": 0.2,
            "theme": {
                "preset": "alabaster-ink",
                "mode": "light",
                "custom": {"accent": "#b55828", "bg": "#f6f4ef", "surface": "#ffffff", "text": "#171b22", "border": "#ddd8ce"},
            },
        },
    )
    assert put_r.status_code == 200
    assert put_r.json()["theme"]["mode"] == "light"

    get_r = client.get("/api/settings")
    assert get_r.status_code == 200
    assert get_r.json()["model"] == "gpt-4o"

    rst_r = client.post("/api/settings/reset-theme")
    assert rst_r.status_code == 200
    assert rst_r.json()["theme"]["preset"] == "graphite-copper"


def test_chat_and_sse_streaming_and_regenerate(monkeypatch):
    monkeypatch.setattr(orch_mod, "is_provider_ready", lambda: True)
    monkeypatch.setattr(plan_mod, "is_provider_ready", lambda: False)
    monkeypatch.setattr(ver_mod, "is_provider_ready", lambda: False)

    def fake_answer(messages, **kwargs):
        return {
            "content": "Verified response from NeuralMind.",
            "model": "gpt-4o-mini",
            "latency_ms": 15,
            "prompt_tokens": 12,
            "completion_tokens": 8,
            "total_tokens": 20,
        }

    def fake_stream(messages, **kwargs):
        yield {"type": "token", "delta": "Streamed "}
        yield {"type": "token", "delta": "answer."}
        yield {"type": "usage", "latency_ms": 18, "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}

    monkeypatch.setattr(orch_mod, "answer", fake_answer)
    monkeypatch.setattr(orch_mod, "stream_answer", fake_stream)

    # Sync /api/chat
    c_res = client.post("/api/chat", json={"message": "Explain microservices cleanly."})
    assert c_res.status_code == 200
    body = c_res.json()
    cid = body["conversation_id"]
    tid = body["task_id"]
    assert body["content"] == "Verified response from NeuralMind."
    assert body["verification"]["verdict"] == "PASSED"

    # Task logs endpoint
    logs_r = client.get(f"/api/agents/runs/{tid}/logs")
    assert logs_r.status_code == 200
    assert len(logs_r.json()["logs"]) >= 1

    # SSE /api/chat/orchestrate
    sse_r = client.post("/api/chat/orchestrate", json={"conversation_id": cid, "message": "Summarize next step"})
    assert sse_r.status_code == 200
    assert "event: complete" in sse_r.text
    assert "Streamed " in sse_r.text

    # Regenerate
    reg_r = client.post(f"/api/conversations/{cid}/regenerate")
    assert reg_r.status_code == 200
    assert reg_r.json()["content"] == "Verified response from NeuralMind."


def test_agents_datasets_code_memory_and_metrics_endpoints():
    agents_r = client.get("/api/agents")
    assert agents_r.status_code == 200
    assert len(agents_r.json()) == 8

    ds_r = client.post(
        "/api/datasets",
        files={"file": ("metrics.csv", b"day,val\n1,10\n2,20\n3,35\n4,40\n", "text/csv")},
    )
    assert ds_r.status_code == 200
    ds_id = ds_r.json()["dataset_id"]
    assert client.get(f"/api/datasets/{ds_id}").status_code == 200

    analyze_r = client.post(f"/api/datasets/{ds_id}/analyze", json={"question": "Any trend?", "include_llm": False})
    assert analyze_r.status_code == 200
    assert "metrics.csv" in analyze_r.json()["analysis"]

    code_r = client.post(
        "/api/code/analyze",
        json={
            "code": "def fib(n):\n    return n if n < 2 else fib(n-1) + fib(n-2)",
            "test_code": "assert fib(6) == 8\nprint('OK')",
            "action": "static",
            "run_sandbox": True,
            "include_llm": False,
        },
    )
    assert code_r.status_code == 200
    assert code_r.json()["static_analysis"]["syntax_valid"] is True
    assert code_r.json()["sandbox_execution"]["exit_code"] == 0

    mem_r = client.post("/api/memory", json={"memory_key": "style", "content": "concise", "scope": "project", "pinned": True})
    assert mem_r.status_code == 200
    mid = mem_r.json()["id"]
    assert any(m["id"] == mid for m in client.get("/api/memory?scope=project").json())
    assert client.delete(f"/api/memory/{mid}").status_code == 200

    metrics_r = client.get("/api/metrics")
    assert metrics_r.status_code == 200
    assert metrics_r.json()["datasets"] >= 1
    assert len(metrics_r.json()["agents"]) == 8


def test_regenerate_preserves_history_on_error_and_code_studio_graceful_fallback(monkeypatch):
    # 1. Regenerate restores messages if provider becomes unavailable
    monkeypatch.setattr(orch_mod, "is_provider_ready", lambda: True)
    monkeypatch.setattr(plan_mod, "is_provider_ready", lambda: False)
    monkeypatch.setattr(ver_mod, "is_provider_ready", lambda: False)
    monkeypatch.setattr(
        orch_mod,
        "answer",
        lambda *a, **kw: {"content": "Initial reply.", "model": "gpt-4o-mini", "latency_ms": 5, "prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10},
    )
    c_res = client.post("/api/chat", json={"message": "Keep this message safe"})
    assert c_res.status_code == 200
    cid = c_res.json()["conversation_id"]
    tid = c_res.json()["task_id"]

    # Simulate provider outage during regenerate
    monkeypatch.setattr(orch_mod, "is_provider_ready", lambda: False)
    reg_fail = client.post(f"/api/conversations/{cid}/regenerate")
    assert reg_fail.status_code == 503
    msgs = client.get(f"/api/conversations/{cid}/messages").json()
    assert len(msgs) == 2
    assert msgs[0]["content"] == "Keep this message safe"

    # Task retry & cancel endpoints
    monkeypatch.setattr(orch_mod, "is_provider_ready", lambda: True)
    retry_r = client.post(f"/api/tasks/{tid}/retry")
    assert retry_r.status_code == 200
    cancel_r = client.post(f"/api/tasks/{tid}/cancel")
    assert cancel_r.status_code == 200

    # 2. Coding Studio still returns static analysis & sandbox output even if LLM fails
    monkeypatch.setattr(api_mod, "is_provider_ready", lambda: True)
    monkeypatch.setattr(code_mod, "is_provider_ready", lambda: True)

    def broken_llm(*a, **kw):
        raise RuntimeError("Simulated upstream 401")

    monkeypatch.setattr(code_mod, "answer", broken_llm)
    cs_r = client.post(
        "/api/code/analyze",
        json={"code": "def inc(x):\n    return x + 1", "test_code": "assert inc(2) == 3", "action": "review", "run_sandbox": True, "include_llm": True},
    )
    assert cs_r.status_code == 200
    body = cs_r.json()
    assert body["static_analysis"]["syntax_valid"] is True
    assert body["sandbox_execution"]["exit_code"] == 0
    assert "Simulated upstream 401" in body["llm_error"]

