"""Typed configuration and model routing settings for NovaCart Support Agent."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class NovaCartSettings(BaseModel):
    """Centralized application settings loaded from environment variables.

    Strictly avoids hardcoding credentials, API keys, or production project IDs.
    Local SQLite/regex/console defaults exist strictly for non-production demo
    and offline testing; production deployments swap to managed GCP services.
    """

    app_name: str = Field(default="novacart_support_agent")

    # Model backend & strategic model routing
    use_vertex_ai: bool = Field(
        default_factory=lambda: _env_bool("GOOGLE_GENAI_USE_VERTEXAI", True)
    )
    gcp_project_id: str | None = Field(
        default_factory=lambda: os.getenv("GOOGLE_CLOUD_PROJECT") or None
    )
    gcp_location: str = Field(
        default_factory=lambda: os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    )
    fast_model: str = Field(
        default_factory=lambda: os.getenv("NOVACART_FAST_MODEL", "gemini-2.5-flash")
    )
    reasoning_model: str = Field(
        default_factory=lambda: os.getenv("NOVACART_REASONING_MODEL", "gemini-2.5-pro")
    )

    # Separated persistence stores (SQLite for local demo; Cloud SQL/Postgres in prod)
    session_db_url: str = Field(
        default_factory=lambda: os.getenv(
            "NOVACART_SESSION_DB_URL",
            "sqlite+aiosqlite:///./data/runtime/novacart_sessions.db",
        )
    )
    order_db_path: str = Field(
        default_factory=lambda: os.getenv(
            "NOVACART_ORDER_DB_PATH",
            "./data/runtime/novacart_store.db",
        )
    )
    memory_db_path: str = Field(
        default_factory=lambda: os.getenv(
            "NOVACART_MEMORY_DB_PATH",
            "./data/runtime/novacart_memory.db",
        )
    )
    vertex_search_datastore: str | None = Field(
        default_factory=lambda: os.getenv("NOVACART_VERTEX_SEARCH_DATASTORE") or None
    )

    # Business rules & HITL guardrails
    hitl_refund_threshold_usd: float = Field(
        default_factory=lambda: float(os.getenv("NOVACART_HITL_REFUND_THRESHOLD_USD", "100.0")),
        gt=0,
    )
    cash_refund_window_days: int = Field(default=30, ge=1)
    store_credit_window_days: int = Field(default=60, ge=1)
    opened_electronics_restocking_fee_rate: float = Field(default=0.15, ge=0.0, le=1.0)

    # Context compaction settings (ADK EventsCompactionConfig)
    compaction_interval: int = Field(default=4, ge=1)
    compaction_overlap_size: int = Field(default=1, ge=0)
    compaction_token_threshold: int = Field(default=8000, ge=500)
    compaction_event_retention_size: int = Field(default=4, ge=1)

    # Observability, privacy & security flags
    log_level: str = Field(default_factory=lambda: os.getenv("NOVACART_LOG_LEVEL", "INFO"))
    enable_cloud_trace: bool = Field(
        default_factory=lambda: _env_bool("NOVACART_ENABLE_CLOUD_TRACE", False)
    )
    enable_cloud_dlp: bool = Field(
        default_factory=lambda: _env_bool("NOVACART_ENABLE_CLOUD_DLP", False)
    )
    use_secret_manager: bool = Field(
        default_factory=lambda: _env_bool("NOVACART_USE_SECRET_MANAGER", False)
    )
    refund_webhook_secret_id: str = Field(
        default_factory=lambda: os.getenv(
            "NOVACART_SECRET_ID_REFUND_WEBHOOK", "novacart-refund-webhook-secret"
        )
    )

    def ensure_runtime_dirs(self) -> None:
        """Create local runtime parent directories when using SQLite files."""
        for db_path in (self.order_db_path, self.memory_db_path):
            if db_path and db_path != ":memory:":
                Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        if self.session_db_url.startswith("sqlite"):
            raw_path = self.session_db_url.split("///", maxsplit=1)[-1]
            if raw_path and raw_path != ":memory:":
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> NovaCartSettings:
    """Return cached settings singleton."""
    settings = NovaCartSettings()
    settings.ensure_runtime_dirs()
    return settings
