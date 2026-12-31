import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)


class Settings:
    """Central runtime configuration loaded from environment and persisted overrides."""

    app_name: str = "NeuralMind AI"
    app_version: str = "2.0.0"
    database_path: Path = ROOT / "data" / "neuralmind.db"
    upload_dir: Path = ROOT / "data" / "uploads"
    dataset_dir: Path = ROOT / "data" / "datasets"
    vector_dir: Path = ROOT / "data" / "vectors"

    # LLM Provider settings (server-side only; never sent to frontend)
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "").strip()
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"

    # RAG settings
    embedding_model: str = os.getenv(
        "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
    ).strip()
    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "15"))
    default_chunk_size: int = int(os.getenv("RAG_CHUNK_SIZE", "850"))
    default_chunk_overlap: int = int(os.getenv("RAG_CHUNK_OVERLAP", "120"))
    default_top_k: int = int(os.getenv("RAG_TOP_K", "6"))
    default_min_score: float = float(os.getenv("RAG_MIN_SCORE", "0.20"))
    default_hybrid_alpha: float = float(os.getenv("RAG_HYBRID_ALPHA", "0.72"))

    # Agent & execution settings
    agent_timeout_s: float = float(os.getenv("AGENT_TIMEOUT_SECONDS", "45"))
    orchestrator_timeout_s: float = float(os.getenv("ORCHESTRATOR_TIMEOUT_SECONDS", "120"))
    max_retries: int = int(os.getenv("LLM_MAX_RETRIES", "2"))

    def reload_env(self) -> None:
        load_dotenv(ROOT / ".env", override=True)
        self.openai_api_key = os.getenv("OPENAI_API_KEY", "").strip()
        self.openai_base_url = os.getenv("OPENAI_BASE_URL", "").strip()
        self.openai_model = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
        self.embedding_model = os.getenv(
            "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        ).strip()
        self.max_upload_mb = int(os.getenv("MAX_UPLOAD_MB", "15"))

    @property
    def provider_configured(self) -> bool:
        return bool(self.openai_api_key)

    def masked_key_hint(self) -> str:
        key = self.openai_api_key
        if not key:
            return ""
        if len(key) <= 10:
            return "*" * len(key)
        return f"{key[:4]}...{key[-4:]}"


settings = Settings()
settings.upload_dir.mkdir(parents=True, exist_ok=True)
settings.dataset_dir.mkdir(parents=True, exist_ok=True)
settings.vector_dir.mkdir(parents=True, exist_ok=True)
settings.database_path.parent.mkdir(parents=True, exist_ok=True)
