"""
Configuration settings for PaperPilot.
"""
import os
from pathlib import Path
from pydantic import BaseModel, Field

class Settings(BaseModel):
    # LLM Settings
    llm_provider: str = Field(default_factory=lambda: os.getenv("PAPERPILOT_LLM_PROVIDER", "mock"))
    llm_api_key: str = Field(default_factory=lambda: os.getenv("PAPERPILOT_LLM_API_KEY", ""))
    llm_model: str = Field(default_factory=lambda: os.getenv("PAPERPILOT_LLM_MODEL", "gpt-4o-mini"))
    llm_base_url: str = Field(default_factory=lambda: os.getenv("PAPERPILOT_LLM_BASE_URL", "https://api.openai.com/v1"))

    # Storage Settings
    data_dir: Path = Field(default_factory=lambda: Path(os.getenv("PAPERPILOT_DATA_DIR", "data")))
    db_path: Path = Field(default_factory=lambda: Path(os.getenv("PAPERPILOT_DB_PATH", "data/paperpilot.db")))
    log_dir: Path = Field(default_factory=lambda: Path(os.getenv("PAPERPILOT_LOG_DIR", "logs")))

    # Safety & Budgets
    max_candidates: int = Field(default_factory=lambda: int(os.getenv("PAPERPILOT_MAX_CANDIDATES", "10")))
    max_selected: int = Field(default_factory=lambda: int(os.getenv("PAPERPILOT_MAX_SELECTED", "5")))
    max_tool_calls: int = Field(default_factory=lambda: int(os.getenv("PAPERPILOT_MAX_TOOL_CALLS", "25")))
    timeout_seconds: int = Field(default_factory=lambda: int(os.getenv("PAPERPILOT_TIMEOUT_SECONDS", "60")))
    max_retries: int = Field(default=3)
    backoff_factor: float = Field(default=1.5)

    # Allowed network domains
    allowed_domains: list[str] = Field(default_factory=lambda: [
        "export.arxiv.org",
        "arxiv.org",
        "api.openai.com",
        "generativelanguage.googleapis.com",
        "openrouter.ai",
        "localhost",
        "127.0.0.1"
    ])

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        if self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

settings = Settings()
