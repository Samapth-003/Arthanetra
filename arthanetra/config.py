"""Settings, read from environment variables or a local .env file.

Every setting has a safe default, so the app runs with no configuration.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ARTHANETRA_", env_file=PROJECT_ROOT / ".env", extra="ignore"
    )

    # Storage. Everything under var_dir is ignored by Git.
    var_dir: Path = PROJECT_ROOT / "var"
    seed_dir: Path = PROJECT_ROOT / "data"

    # Local servers. 127.0.0.1 means "this computer only".
    host: str = "127.0.0.1"
    api_port: int = 8000
    ui_port: int = 8501

    # Administration. `arthanetra init` writes a random password to .env.
    admin_password: str = ""
    session_minutes: int = 120

    # PDF limits.
    max_pdf_mb: int = 60
    max_pages: int = 800
    parser_timeout_seconds: int = 900
    parser_workers: int = Field(default=3, ge=1, le=16)

    # Remote downloads. Only these HTTPS hosts can ever be contacted.
    approved_hosts: str = (
        "www.bseindia.com,nsearchives.nseindia.in,www.infosys.com,www.tcs.com,www.wipro.com,api.gdeltproject.org,"
        "raw.githubusercontent.com")
    download_timeout_seconds: int = 120
    download_pause_seconds: float = 3.0

    # Scanned pages.
    ocr_enabled: bool = True
    ocr_max_pages: int = 30
    ocr_dpi: int = 200
    ocr_min_confidence: float = 0.95

    # Every filing that the collecting job on GitHub has read. Leave it empty to read new filings only from BSE.
    starter_url: str = "https://raw.githubusercontent.com/Samapth-003/Arthanetra/main/data/starter"

    # What the app fetches by itself while it is open: share prices and new results.
    auto_update: bool = True
    check_results_minutes: int = 30

    # Optional semantic search and language model.
    semantic_enabled: bool = True
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    llm_backend: str = "none"  # "none" or "transformers"
    llm_model: str = "Qwen/Qwen2.5-1.5B-Instruct"
    llm_max_new_tokens: int = 220
    sentiment_backend: str = "trained"  # "trained", "words" or "finbert"
    sentiment_model: str = "ProsusAI/finbert"
    sentiment_max_sentences: int = 400
    models_offline: bool = False

    @property
    def db_path(self) -> Path:
        return self.var_dir / "arthanetra.db"

    @property
    def pdf_dir(self) -> Path:
        return self.var_dir / "pdfs"

    @property
    def model_dir(self) -> Path:
        return self.var_dir / "models"

    @property
    def host_allowlist(self) -> set[str]:
        return {h.strip().lower() for h in self.approved_hosts.split(",") if h.strip()}

    def ensure_dirs(self) -> None:
        self.pdf_dir.mkdir(parents=True, exist_ok=True)
        self.model_dir.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
