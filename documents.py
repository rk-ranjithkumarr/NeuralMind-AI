from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import numpy as np
from docx import Document as DocxDocument
from pypdf import PdfReader

from ..config import settings
from ..db import connect, get_setting
from .vector_store import VectorRecord, vector_store

_MODEL_LOCK = threading.Lock()
_EMBED_MODEL: Any = None
_MEM_CACHE_LOCK = threading.Lock()
_MEM_EMBED_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_MEM_CACHE_MAX = 512

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of",
    "with", "by", "from", "as", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would", "could", "should",
    "this", "that", "these", "those", "it", "its", "they", "their", "them", "we",
    "our", "you", "your", "can", "may", "not", "if", "then", "than", "so", "such",
    "into", "over", "after", "before", "about", "between", "through", "which", "who",
    "what", "when", "where", "why", "how", "all", "any", "each", "more", "most",
}


@dataclass
class ExtractedSection:
    page_number: int
    section_title: str
    text: str


@dataclass
class ChunkItem:
    chunk_index: int
    page_number: int
    section_title: str
    content: str
    keywords: str


def _rag_config() -> dict[str, Any]:
    saved = get_setting("app_settings", {}) or {}
    return {
        "chunk_size": int(saved.get("rag_chunk_size") or settings.default_chunk_size),
        "chunk_overlap": int(saved.get("rag_chunk_overlap") or settings.default_chunk_overlap),
        "top_k": int(saved.get("rag_top_k") or settings.default_top_k),
        "min_score": float(saved.get("rag_min_score") if saved.get("rag_min_score") is not None else settings.default_min_score),
        "hybrid_alpha": float(saved.get("rag_hybrid_alpha") if saved.get("rag_hybrid_alpha") is not None else settings.default_hybrid_alpha),
    }


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tokenize(text: str) -> list[str]:
    return [
        tok for tok in re.findall(r"[a-z0-9_]{2,}", text.lower())
        if tok not in _STOPWORDS
    ]


def _extract_keywords(text: str, top_n: int = 8) -> str:
    tokens = _tokenize(text)
    if not tokens:
        return ""
    counts = Counter(tokens)
    return ", ".join(word for word, _ in counts.most_common(top_n))


def extract_entities(text: str, max_items: int = 16) -> list[dict[str, str]]:
    """Deterministic key entity & metric extraction (organizations, terms, metrics, dates, emails)."""
    entities: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(val: str, kind: str) -> None:
        cleaned = re.sub(r"\s+", " ", val).strip(" .,;:()[]{}")
        if not cleaned or len(cleaned) < 2 or cleaned.lower() in seen:
            return
        seen.add(cleaned.lower())
        entities.append({"text": cleaned, "type": kind})

    # Dates & years
    for m in re.findall(r"\b(?:\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4}|(?:19|20)\d{2})\b", text):
        _add(m, "DATE")
    # Percentages & monetary/numeric metrics
    for m in re.findall(r"(?:\$\s?\d[\d,]*(?:\.\d+)?(?:\s?[KMBTkmbt])?|\b\d+(?:\.\d+)?%)", text):
        _add(m, "METRIC")
    # Emails / URLs
    for m in re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text):
        _add(m, "CONTACT")
    # Capitalized multi-word proper nouns / technical acronyms
    for m in re.findall(r"\b[A-Z][A-Za-z0-9&-]+(?:\s+[A-Z][A-Za-z0-9&-]+){1,3}\b", text):
        if m.split()[0].lower() not in _STOPWORDS:
            _add(m, "CONCEPT")
    for m in re.findall(r"\b[A-Z]{2,8}\b", text):
        if m not in {"THE", "AND", "FOR", "NOT", "BUT", "WITH", "FROM", "THIS", "THAT"}:
            _add(m, "ACRONYM")

    # Top domain keywords
    for kw in _extract_keywords(text, top_n=6).split(", "):
        if kw:
            _add(kw, "KEYPHRASE")

    return entities[:max_items]


def extractive_summary(text: str, max_sentences: int = 4) -> str:
    """Create an immediate extractive summary without requiring an LLM call."""
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    sentences = [s.strip() for s in sentences if len(s.strip()) >= 25]
    if not sentences:
        return clean[:420] + ("..." if len(clean) > 420 else "")
    if len(sentences) <= max_sentences:
        return " ".join(sentences)

    tf = Counter(_tokenize(clean))
    max_tf = max(tf.values(), default=1)
    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(sentences[:60]):
        toks = _tokenize(sent)
        if not toks:
            continue
        score = sum(tf[t] / max_tf for t in toks) / math.sqrt(len(toks) + 1)
        if idx < 3:
            score *= 1.15
        scored.append((score, idx, sent))
    if not scored:
        return " ".join(sentences[:max_sentences])
    top = sorted(scored, key=lambda x: x[0], reverse=True)[:max_sentences]
    top_ordered = sorted(top, key=lambda x: x[1])
    return " ".join(s for _, _, s in top_ordered)


def extract_sections(path: Path) -> tuple[list[ExtractedSection], int]:
    """Extract structured page/section blocks from PDF, DOCX, or TXT files."""
    suffix = path.suffix.lower()
    sections: list[ExtractedSection] = []

    if suffix == ".pdf":
        reader = PdfReader(str(path))
        page_count = max(1, len(reader.pages))
        for page_idx, page in enumerate(reader.pages, start=1):
            raw = page.extract_text() or ""
            cleaned = re.sub(r"\r\n?", "\n", raw).strip()
            if cleaned:
                first_line = cleaned.splitlines()[0].strip()
                heading = first_line[:80] if len(first_line) <= 80 else f"Page {page_idx}"
                sections.append(ExtractedSection(page_number=page_idx, section_title=heading, text=cleaned))
        return sections, page_count

    if suffix == ".docx":
        doc = DocxDocument(str(path))
        current_heading = "Document Body"
        buffer: list[str] = []
        para_idx = 0
        for p in doc.paragraphs:
            txt = p.text.strip()
            if not txt:
                continue
            style_name = (p.style.name or "").lower() if p.style else ""
            if "heading" in style_name:
                if buffer:
                    sections.append(
                        ExtractedSection(
                            page_number=1 + (para_idx // 25),
                            section_title=current_heading,
                            text="\n".join(buffer),
                        )
                    )
                    buffer = []
                current_heading = txt[:90]
            else:
                buffer.append(txt)
            para_idx += 1

        # Extract tables so structured DOCX data isn't silently dropped
        for t_idx, table in enumerate(doc.tables, start=1):
            table_rows: list[str] = []
            for row in table.rows:
                cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(cells):
                    table_rows.append(" | ".join(cells))
            if table_rows:
                buffer.append(f"[Table {t_idx}]\n" + "\n".join(table_rows))

        if buffer:
            sections.append(
                ExtractedSection(
                    page_number=max(1, 1 + (para_idx // 25)),
                    section_title=current_heading,
                    text="\n".join(buffer),
                )
            )
        page_est = max(1, (para_idx // 25) + 1)
        return sections, page_est

    if suffix in {".txt", ".md"}:
        raw = path.read_text(encoding="utf-8", errors="replace")
        raw = re.sub(r"\r\n?", "\n", raw).strip()
        if not raw:
            return [], 1
        current_heading = "Document Text"
        buffer: list[str] = []
        char_count = 0
        for line in raw.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                if buffer:
                    sections.append(
                        ExtractedSection(
                            page_number=1 + (char_count // 2800),
                            section_title=current_heading,
                            text="\n".join(buffer),
                        )
                    )
                    buffer = []
                current_heading = stripped.lstrip("#").strip()[:90] or "Section"
            else:
                buffer.append(line)
                char_count += len(line) + 1
        if buffer:
            sections.append(
                ExtractedSection(
                    page_number=1 + (char_count // 2800),
                    section_title=current_heading,
                    text="\n".join(buffer),
                )
            )
        return sections, max(1, 1 + (len(raw) // 2800))

    raise ValueError("Unsupported file. Upload PDF, TXT, MD, or DOCX.")


def extract_text(path: Path) -> str:
    """Backward-compatible helper returning full extracted document text."""
    sections, _ = extract_sections(path)
    return "\n\n".join(s.text for s in sections)


def _split_text_smart(text: str, size: int = 850, overlap: int = 120) -> list[str]:
    """Sentence- and paragraph-aware sliding window chunker."""
    size = max(150, min(int(size), 4000))
    overlap = max(0, min(int(overlap), size // 2))
    normalized = re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text)).strip()
    if not normalized:
        return []
    if len(normalized) <= size:
        return [normalized]

    # Split into natural segments (paragraphs / sentences)
    paragraphs = [p.strip() for p in re.split(r"\n\n+", normalized) if p.strip()]
    units: list[str] = []
    for para in paragraphs:
        if len(para) <= size:
            units.append(para)
        else:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", para) if s.strip()]
            for s in sents:
                if len(s) <= size:
                    units.append(s)
                else:
                    # Hard slice fallback for very long unbroken text
                    for i in range(0, len(s), max(1, size - overlap)):
                        units.append(s[i : i + size])

    chunks_out: list[str] = []
    current: list[str] = []
    current_len = 0

    for unit in units:
        sep_len = 2 if current else 0
        if current and current_len + sep_len + len(unit) > size:
            chunk_str = "\n\n".join(current).strip()
            if chunk_str:
                chunks_out.append(chunk_str)
            # Carry tail overlap
            if overlap > 0 and chunk_str:
                tail = chunk_str[-overlap:]
                # Align tail on word boundary if possible
                ws = tail.find(" ")
                if 0 < ws < len(tail) - 10:
                    tail = tail[ws + 1 :]
                current = [tail, unit]
                current_len = len(tail) + 2 + len(unit)
            else:
                current = [unit]
                current_len = len(unit)
        else:
            current.append(unit)
            current_len += sep_len + len(unit)

    if current:
        final_chunk = "\n\n".join(current).strip()
        if final_chunk:
            chunks_out.append(final_chunk)
    return chunks_out


def chunks(text: str, size: int = 850, overlap: int = 120) -> list[str]:
    """Backward-compatible chunking API."""
    return _split_text_smart(text, size=size, overlap=overlap)


def build_chunks_from_sections(
    sections: list[ExtractedSection],
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> list[ChunkItem]:
    cfg = _rag_config()
    size = chunk_size or cfg["chunk_size"]
    overlap = chunk_overlap if chunk_overlap is not None else cfg["chunk_overlap"]
    items: list[ChunkItem] = []
    idx = 0
    for sec in sections:
        parts = _split_text_smart(sec.text, size=size, overlap=overlap)
        for part in parts:
            items.append(
                ChunkItem(
                    chunk_index=idx,
                    page_number=sec.page_number,
                    section_title=sec.section_title,
                    content=part,
                    keywords=_extract_keywords(part),
                )
            )
            idx += 1
    return items


def _get_embedder():
    """Lazy-load SentenceTransformer so server startup and non-RAG tests stay instant."""
    global _EMBED_MODEL
    with _MODEL_LOCK:
        if _EMBED_MODEL is not None:
            return _EMBED_MODEL
        from sentence_transformers import SentenceTransformer

        try:
            _EMBED_MODEL = SentenceTransformer(settings.embedding_model, local_files_only=True)
        except Exception:
            _EMBED_MODEL = SentenceTransformer(settings.embedding_model)
        return _EMBED_MODEL


def _cache_key(text: str) -> str:
    return hashlib.sha256(f"{settings.embedding_model}::{text}".encode("utf-8")).hexdigest()


def embed(texts: list[str]) -> list[list[float]]:
    """Generate L2-normalized embeddings with LRU + SQLite caching."""
    if not texts:
        return []

    keys = [_cache_key(t) for t in texts]
    results: dict[int, list[float]] = {}
    missing_indices: list[int] = []

    with _MEM_CACHE_LOCK:
        for i, key in enumerate(keys):
            if key in _MEM_EMBED_CACHE:
                _MEM_EMBED_CACHE.move_to_end(key)
                results[i] = _MEM_EMBED_CACHE[key]
            else:
                missing_indices.append(i)

    if missing_indices:
        missing_keys = [keys[i] for i in missing_indices]
        placeholders = ",".join("?" for _ in missing_keys)
        with connect() as c:
            rows = c.execute(
                f"SELECT text_hash, embedding FROM embedding_cache WHERE text_hash IN ({placeholders})",
                missing_keys,
            ).fetchall()
        db_hits = {r["text_hash"]: json.loads(r["embedding"]) for r in rows}
        still_missing: list[int] = []
        for i in missing_indices:
            k = keys[i]
            if k in db_hits:
                vec = db_hits[k]
                results[i] = vec
                with _MEM_CACHE_LOCK:
                    _MEM_EMBED_CACHE[k] = vec
                    if len(_MEM_EMBED_CACHE) > _MEM_CACHE_MAX:
                        _MEM_EMBED_CACHE.popitem(last=False)
            else:
                still_missing.append(i)
    else:
        still_missing = []

    if still_missing:
        model = _get_embedder()
        to_encode = [texts[i] for i in still_missing]
        vectors = model.encode(to_encode, normalize_embeddings=True).tolist()
        to_insert: list[tuple[str, str, str]] = []
        for i, vec in zip(still_missing, vectors):
            k = keys[i]
            results[i] = vec
            to_insert.append((k, settings.embedding_model, json.dumps(vec)))
            with _MEM_CACHE_LOCK:
                _MEM_EMBED_CACHE[k] = vec
                if len(_MEM_EMBED_CACHE) > _MEM_CACHE_MAX:
                    _MEM_EMBED_CACHE.popitem(last=False)
        with connect() as c:
            c.executemany(
                "INSERT OR IGNORE INTO embedding_cache(text_hash, model_name, embedding) VALUES(?,?,?)",
                to_insert,
            )

    return [results[i] for i in range(len(texts))]


def find_duplicate_document(sha256_hash: str, conversation_id: str | None, scope: str) -> dict[str, Any] | None:
    with connect() as c:
        if scope == "global":
            row = c.execute(
                "SELECT id, filename, chunk_count, page_count, summary FROM documents WHERE sha256=? AND scope='global' AND status='INDEXED' LIMIT 1",
                (sha256_hash,),
            ).fetchone()
        else:
            row = c.execute(
                "SELECT id, filename, chunk_count, page_count, summary FROM documents WHERE sha256=? AND conversation_id=? AND status='INDEXED' LIMIT 1",
                (sha256_hash, conversation_id),
            ).fetchone()
    return dict(row) if row else None


def ingest_document(
    doc_id: str,
    filename: str,
    stored_path: Path,
    file_size: int,
    sha256_hash: str,
    conversation_id: str | None,
    scope: str = "conversation",
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
) -> dict[str, Any]:
    """Extract, summarize, extract entities, chunk, embed, and persist atomically."""
    sections, page_count = extract_sections(stored_path)
    full_text = "\n\n".join(s.text for s in sections).strip()
    if not full_text:
        raise ValueError("No readable text was found in this document (scanned PDFs require OCR).")

    chunk_items = build_chunks_from_sections(sections, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    if not chunk_items:
        raise ValueError("Document yielded zero indexable text chunks.")

    vectors = embed([c.content for c in chunk_items])
    summary = extractive_summary(full_text)
    entities = extract_entities(full_text)
    file_type = stored_path.suffix.lower().lstrip(".")

    with connect() as c:
        c.execute(
            """
            INSERT INTO documents(
                id, filename, stored_path, conversation_id, file_type, file_size, sha256,
                scope, page_count, chunk_count, summary, entities_json, status
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                doc_id,
                filename,
                str(stored_path),
                None if scope == "global" else conversation_id,
                file_type,
                file_size,
                sha256_hash,
                scope,
                page_count,
                len(chunk_items),
                summary,
                json.dumps(entities),
                "INDEXED",
            ),
        )
        c.executemany(
            """
            INSERT INTO chunks(document_id, chunk_index, page_number, section_title, content, keywords, embedding)
            VALUES(?,?,?,?,?,?,?)
            """,
            [
                (
                    doc_id,
                    item.chunk_index,
                    item.page_number,
                    item.section_title,
                    item.content,
                    item.keywords,
                    json.dumps(vec),
                )
                for item, vec in zip(chunk_items, vectors)
            ],
        )

    vector_store.invalidate()
    return {
        "document_id": doc_id,
        "filename": filename,
        "file_type": file_type,
        "file_size": file_size,
        "scope": scope,
        "page_count": page_count,
        "chunks_indexed": len(chunk_items),
        "summary": summary,
        "entities": entities,
        "status": "INDEXED",
    }


def index_document(doc_id: str, text: str, chunk_size: int | None = None, chunk_overlap: int | None = None) -> int:
    """Index raw text for an existing document row (backward-compatible API)."""
    cfg = _rag_config()
    parts = _split_text_smart(
        text,
        size=chunk_size or cfg["chunk_size"],
        overlap=chunk_overlap if chunk_overlap is not None else cfg["chunk_overlap"],
    )
    if not parts:
        raise ValueError("No readable text was found in this document.")
    vectors = embed(parts)
    with connect() as c:
        c.executemany(
            "INSERT INTO chunks(document_id, chunk_index, page_number, section_title, content, keywords, embedding) VALUES(?,?,?,?,?,?,?)",
            [(doc_id, i, 1, "Section", part, _extract_keywords(part), json.dumps(vector)) for i, (part, vector) in enumerate(zip(parts, vectors))],
        )
        c.execute("UPDATE documents SET chunk_count=?, status='INDEXED' WHERE id=?", (len(parts), doc_id))
    vector_store.invalidate()
    return len(parts)


def reindex_document(doc_id: str, chunk_size: int | None = None, chunk_overlap: int | None = None) -> dict[str, Any]:
    with connect() as c:
        row = c.execute("SELECT id, filename, stored_path FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not row:
        raise FileNotFoundError("Document not found.")
    path = Path(row["stored_path"])
    if not path.exists():
        raise FileNotFoundError("Stored document file is missing on disk.")

    sections, page_count = extract_sections(path)
    full_text = "\n\n".join(s.text for s in sections).strip()
    chunk_items = build_chunks_from_sections(sections, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    if not chunk_items:
        raise ValueError("Re-indexing produced zero chunks.")
    vectors = embed([item.content for item in chunk_items])
    summary = extractive_summary(full_text)
    entities = extract_entities(full_text)

    with connect() as c:
        c.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        c.executemany(
            "INSERT INTO chunks(document_id, chunk_index, page_number, section_title, content, keywords, embedding) VALUES(?,?,?,?,?,?,?)",
            [
                (doc_id, item.chunk_index, item.page_number, item.section_title, item.content, item.keywords, json.dumps(vec))
                for item, vec in zip(chunk_items, vectors)
            ],
        )
        c.execute(
            "UPDATE documents SET page_count=?, chunk_count=?, summary=?, entities_json=?, status='INDEXED', error_message='' WHERE id=?",
            (page_count, len(chunk_items), summary, json.dumps(entities), doc_id),
        )
    vector_store.invalidate()
    return {"document_id": doc_id, "filename": row["filename"], "page_count": page_count, "chunks_indexed": len(chunk_items)}


def delete_document(doc_id: str) -> bool:
    with connect() as c:
        row = c.execute("SELECT stored_path FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not row:
            return False
        c.execute("DELETE FROM chunks WHERE document_id=?", (doc_id,))
        c.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    Path(row["stored_path"]).unlink(missing_ok=True)
    vector_store.invalidate()
    return True


def list_documents(
    conversation_id: str | None = None,
    query: str = "",
    file_type: str = "",
    scope: str = "",
) -> list[dict[str, Any]]:
    sql = """
        SELECT id, filename, file_type, file_size, sha256, conversation_id, scope,
               page_count, chunk_count, summary, entities_json, status, created_at
        FROM documents
        WHERE 1=1
    """
    params: list[Any] = []
    if conversation_id:
        sql += " AND (conversation_id=? OR scope='global' OR conversation_id IS NULL)"
        params.append(conversation_id)
    if scope in {"conversation", "global"}:
        sql += " AND scope=?"
        params.append(scope)
    if file_type:
        sql += " AND lower(file_type)=?"
        params.append(file_type.lower().lstrip("."))
    if query.strip():
        like = f"%{query.strip().lower()}%"
        sql += " AND (lower(filename) LIKE ? OR lower(summary) LIKE ?)"
        params.extend([like, like])
    sql += " ORDER BY created_at DESC"
    with connect() as c:
        rows = c.execute(sql, params).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            item["entities"] = json.loads(item.pop("entities_json") or "[]")
        except Exception:
            item["entities"] = []
        out.append(item)
    return out


def get_document(doc_id: str) -> dict[str, Any] | None:
    with connect() as c:
        doc = c.execute(
            """
            SELECT id, filename, file_type, file_size, sha256, conversation_id, scope,
                   page_count, chunk_count, summary, entities_json, status, created_at
            FROM documents WHERE id=?
            """,
            (doc_id,),
        ).fetchone()
        if not doc:
            return None
        chunks_rows = c.execute(
            "SELECT id, chunk_index, page_number, section_title, content, keywords FROM chunks WHERE document_id=? ORDER BY chunk_index",
            (doc_id,),
        ).fetchall()
    item = dict(doc)
    try:
        item["entities"] = json.loads(item.pop("entities_json") or "[]")
    except Exception:
        item["entities"] = []
    item["chunks"] = [dict(ch) for ch in chunks_rows]
    return item


def _bm25_scores(query: str, records: list[VectorRecord]) -> dict[int, float]:
    """Compute normalized BM25 lexical relevance scores across candidate chunks."""
    q_terms = _tokenize(query)
    if not q_terms or not records:
        return {}
    docs_tokens = [_tokenize(f"{r.section_title} {r.content} {r.keywords}") for r in records]
    n_docs = len(docs_tokens)
    avg_dl = sum(len(d) for d in docs_tokens) / max(1, n_docs)
    df: Counter[str] = Counter()
    for d in docs_tokens:
        for t in set(d):
            df[t] += 1

    k1 = 1.5
    b = 0.75
    raw_scores: dict[int, float] = {}
    for rec, d_toks in zip(records, docs_tokens):
        tf = Counter(d_toks)
        dl = len(d_toks)
        score = 0.0
        for qt in q_terms:
            if qt not in tf:
                continue
            idf = math.log(1.0 + (n_docs - df[qt] + 0.5) / (df[qt] + 0.5))
            freq = tf[qt]
            denom = freq + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))
            score += idf * (freq * (k1 + 1.0)) / max(1e-6, denom)
        raw_scores[rec.chunk_id] = score

    max_bm25 = max(raw_scores.values(), default=0.0)
    if max_bm25 <= 0:
        return {cid: 0.0 for cid in raw_scores}
    return {cid: val / max_bm25 for cid, val in raw_scores.items()}


def retrieve(
    question: str,
    limit: int | None = None,
    conversation_id: str | None = None,
    document_ids: list[str] | None = None,
    file_types: list[str] | None = None,
    include_global: bool = True,
    min_score: float | None = None,
    hybrid_alpha: float | None = None,
) -> list[dict[str, Any]]:
    """Hybrid semantic + BM25 retrieval with metadata filtering and relevance cutoff."""
    if not question or not question.strip():
        return []
    cfg = _rag_config()
    k = limit or cfg["top_k"]
    threshold = cfg["min_score"] if min_score is None else float(min_score)
    alpha = cfg["hybrid_alpha"] if hybrid_alpha is None else max(0.0, min(1.0, float(hybrid_alpha)))

    q_vec = np.asarray(embed([question])[0], dtype=np.float32)
    candidate_pool = vector_store.search(
        query_vector=q_vec,
        top_k=max(k * 4, 24),
        conversation_id=conversation_id,
        document_ids=document_ids,
        file_types=file_types,
        include_global=include_global,
    )
    if not candidate_pool:
        return []

    records = [rec for rec, _ in candidate_pool]
    bm25_map = _bm25_scores(question, records)

    ranked: list[dict[str, Any]] = []
    for rec, sem_score in candidate_pool:
        lex_score = bm25_map.get(rec.chunk_id, 0.0)
        combined = alpha * sem_score + (1.0 - alpha) * lex_score
        if combined < threshold:
            continue
        ranked.append(
            {
                "chunk_id": rec.chunk_id,
                "document_id": rec.document_id,
                "filename": rec.filename,
                "file_type": rec.file_type,
                "scope": rec.scope,
                "page_number": rec.page_number,
                "section_title": rec.section_title,
                "chunk_index": rec.chunk_index,
                "content": rec.content,
                "score": round(combined, 4),
                "semantic_score": round(sem_score, 4),
                "lexical_score": round(lex_score, 4),
            }
        )

    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked[:k]
