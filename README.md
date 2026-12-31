# NeuralMind AI — Multi-Agent Intelligence Platform

A local-first, portfolio-grade multi-agent AI intelligence platform built with **FastAPI**, **vanilla JavaScript**, **SQLite**, **OpenAI-compatible LLMs**, **Sentence Transformers + BM25 Hybrid RAG**, **NumPy/SciPy Data Profiling**, and **AST + Isolated Subprocess Code Verification**.

## Core Capabilities

### 1. 8-Agent Orchestration Engine
- **Master Orchestrator Agent**: Decomposes objectives, routes tasks intelligently (never running irrelevant agents), tracks state (`PENDING -> RUNNING -> COMPLETED / FAILED / CANCELLED`), retries transient errors, supports mid-flight cancellation, and consolidates verified responses.
- **Research Agent**: Multi-section structured research with comparative analysis, gap identification, and source tracking.
- **Document Intelligence Agent**: Hybrid semantic + BM25 retrieval across PDF, DOCX (paragraphs + tables), TXT, and Markdown with page/section citations, summaries, and entity extraction.
- **Coding Agent**: AST static analyzer (syntax, unused imports, mutable defaults, bare except, security checks, complexity), code review, optimization, unit test synthesis, and isolated subprocess execution (never running untrusted code in-process).
- **Data Analysis Agent**: CSV, TSV, and Excel (`.xlsx`) profiling, missing value & duplicate audits, IQR/Z-score anomaly detection, Pearson correlations, linear trends, and interactive SVG charts.
- **Planning & Reasoning Agent**: Structured execution plans with dependency tracking, alternative evaluation, and dynamic replanning on step failure.
- **Verification & Quality Agent**: Audits completeness, code AST syntax, document citations, dataset grounding, and evidence classification (`Evidence` vs `Interpretation` vs `Unverified`) with revision feedback loops.
- **Memory & Context Agent**: Strictly isolated conversation history + automatic rolling summarization + user-controlled persistent project memory.

### 2. Platform Workspace & Centralized Theme System
- **AI Workspace**: Real-time SSE multi-agent pipeline trace, mode selector, message copy/regenerate, memory pinning, and markdown/code rendering.
- **Agent Control Center**: Live agent status cards, filterable execution history, detailed task logs, retry & cancellation controls.
- **Knowledge Base**: Drag-and-drop multi-file upload, SHA-256 deduplication, hybrid search score inspector, document summaries, entity tags, re-indexing, and deletion.
- **Data & Code Studio**: Interactive dataset profiler with SVG charts + Python AST analyzer and isolated test runner.
- **Intelligence Metrics**: KPI telemetry, token accounting, live provider health verification, and scoped memory manager.
- **Theme Studio**: 100% CSS custom-property token architecture with 5 curated themes, Light/Dark modes, custom color pickers (Accent, Background, Surface, Text, Borders), live preview, persistent storage (`localStorage` + SQLite), and one-click reset.

## Requirements & Setup (Windows 10/11, Python 3.11.9)

```cmd
cd /d "%USERPROFILE%\Downloads\NeuralMind_AI\NeuralMind_AI"
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
```

Add your `OPENAI_API_KEY` to `.env` (or leave blank to explore local RAG search, data profiling, AST code verification, and UI in Demo mode).

Start the server:
```cmd
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` (API docs at `http://127.0.0.1:8000/docs`).

## Tests
```cmd
pytest -v
```
