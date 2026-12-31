from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from .config import settings
from .db import init_db
from .routes.api import router

ROOT = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize SQLite schema and workspace directories on application startup."""
    init_db()
    yield


app = FastAPI(
    title="NeuralMind AI API",
    version=settings.app_version,
    description="Multi-Agent AI Intelligence Platform with Hybrid Document RAG, Data Profiling, Code Verification & Orchestration.",
    lifespan=lifespan,
)

app.include_router(router)
app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")


@app.get("/")
def home():
    return FileResponse(ROOT / "frontend" / "index.html")
