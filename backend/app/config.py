"""All settings come from environment variables, so Railway and local runs share one code path."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def _list(name: str) -> list[str]:
    return [v.strip() for v in os.getenv(name, "").split(",") if v.strip()]


def _public_base_url() -> str:
    explicit = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    if explicit:
        return explicit
    railway_domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
    return f"https://{railway_domain}" if railway_domain else ""


@dataclass
class Settings:
    # LLM provider: "anthropic" or "openai" (any OpenAI-compatible API, including Ollama's /v1).
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "openai").lower())
    main_model: str = field(default_factory=lambda: os.getenv("MAIN_MODEL", ""))
    # Cheaper model for housekeeping: chat titles, context summaries, memory extraction.
    small_model: str = field(default_factory=lambda: os.getenv("SMALL_MODEL", ""))
    openai_base_url: str = field(default_factory=lambda: os.getenv("OPENAI_BASE_URL", ""))
    anthropic_effort: str = field(default_factory=lambda: os.getenv("ANTHROPIC_EFFORT", "medium"))
    anthropic_refusal_fallback: bool = field(default_factory=lambda: _bool("ANTHROPIC_REFUSAL_FALLBACK", True))

    # Context management
    context_max_input_tokens: int = field(default_factory=lambda: _int("CONTEXT_MAX_INPUT_TOKENS", 100_000))
    max_agent_steps: int = field(default_factory=lambda: _int("MAX_AGENT_STEPS", 12))

    # Memory
    memory_auto_extract: bool = field(default_factory=lambda: _bool("MEMORY_AUTO_EXTRACT", True))
    scratchpad_ttl_hours: int = field(default_factory=lambda: _int("SCRATCHPAD_TTL_HOURS", 24))
    session_idle_minutes: int = field(default_factory=lambda: _int("SESSION_IDLE_MINUTES", 60))

    # Storage
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "") or "sqlite:///./data/assistant.db")
    workspace_dir: str = field(default_factory=lambda: os.getenv("WORKSPACE_DIR", "./data/workspace"))

    # Browser
    browser_enabled: bool = field(default_factory=lambda: _bool("BROWSER_ENABLED", True))
    browser_idle_seconds: int = field(default_factory=lambda: _int("BROWSER_IDLE_SECONDS", 300))
    browser_allow_private_hosts: bool = field(default_factory=lambda: _bool("BROWSER_ALLOW_PRIVATE_HOSTS", False))
    searxng_url: str = field(default_factory=lambda: os.getenv("SEARXNG_URL", ""))
    # Optional search APIs, tried before keyless scraping (which search engines often block from servers).
    brave_search_api_key: str = field(default_factory=lambda: os.getenv("BRAVE_SEARCH_API_KEY", ""))
    # RAG: uploaded documents are embedded with OpenAI and kept for this many days.
    rag_retention_days: int = field(default_factory=lambda: int(os.getenv("RAG_RETENTION_DAYS", "90")))
    embedding_model: str = field(default_factory=lambda: os.getenv("EMBEDDING_MODEL", "text-embedding-3-small"))
    embedding_dimensions: int = field(default_factory=lambda: int(os.getenv("EMBEDDING_DIMENSIONS", "512")))
    exa_api_key: str = field(default_factory=lambda: os.getenv("EXA_API_KEY", ""))
    tavily_api_key: str = field(default_factory=lambda: os.getenv("TAVILY_API_KEY", ""))

    # Web API access
    app_access_key: str = field(default_factory=lambda: os.getenv("APP_ACCESS_KEY", ""))
    # On Railway the API is public, so it refuses requests until APP_ACCESS_KEY is set.
    on_railway: bool = field(default_factory=lambda: bool(os.getenv("RAILWAY_ENVIRONMENT_NAME")
                                                          or os.getenv("RAILWAY_PROJECT_ID")))
    allowed_origins: list[str] = field(default_factory=lambda: _list("ALLOWED_ORIGINS") or ["*"])

    # Telegram
    telegram_bot_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_allowed_user_ids: list[str] = field(default_factory=lambda: _list("TELEGRAM_ALLOWED_USER_IDS"))
    telegram_webhook_secret: str = field(default_factory=lambda: os.getenv("TELEGRAM_WEBHOOK_SECRET", ""))
    # "webhook" (needs a public URL), "polling" (local dev), or "auto".
    telegram_mode: str = field(default_factory=lambda: os.getenv("TELEGRAM_MODE", "auto").lower())
    public_base_url: str = field(default_factory=_public_base_url)

    # Models offered in the web UI's model picker (comma separated). MAIN_MODEL is always included.
    available_models: list[str] = field(default_factory=lambda: _list("AVAILABLE_MODELS"))
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "10")))

    owner_name: str = field(default_factory=lambda: os.getenv("OWNER_NAME", "Parth"))
    owner_timezone: str = field(default_factory=lambda: os.getenv("OWNER_TIMEZONE", "Asia/Singapore"))

    def __post_init__(self) -> None:
        if not self.main_model:
            self.main_model = "claude-opus-5-5" if self.llm_provider == "anthropic" else "gpt-4.1-mini"
        if not self.small_model:
            self.small_model = "claude-haiku-5-5" if self.llm_provider == "anthropic" else (
                self.main_model)  # gpt-4.1-nano was retired; the main model does housekeeping too
        if not self.available_models:
            self.available_models = {
                "anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
                "openai": ["gpt-4.1-mini", "gpt-4.1", "gpt-5-mini", "gpt-5"],
            }.get(self.llm_provider, [])
        self.available_models = list(dict.fromkeys([self.main_model, *self.available_models]))
        # Railway hands out postgres:// or postgresql://; SQLAlchemy 2.1 maps a bare postgresql://
        # to psycopg 3, so name the installed psycopg2 driver explicitly.
        for prefix in ("postgres://", "postgresql://"):
            if self.database_url.startswith(prefix):
                self.database_url = "postgresql+psycopg2://" + self.database_url[len(prefix):]
                break


settings = Settings()
