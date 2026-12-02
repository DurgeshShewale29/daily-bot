"""Configuration loader for environment variables and secrets."""

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(env_path: Path | None = None) -> None:
    """Load key-value pairs from .env into os.environ if not already set."""
    if env_path is None:
        env_path = Path(__file__).resolve().parent.parent / ".env"

    if not env_path.is_file():
        return

    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, val = stripped.split("=", 1)
            key = key.strip()
            val = val.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = val


load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Application settings read from environment variables."""

    telegram_bot_token: str
    telegram_webhook_secret: str
    gemini_api_key: str
    gemini_model: str
    public_url: str
    allowed_user_id: str | None
    llm_daily_soft_limit: int
    llm_provider: str = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"


def get_settings() -> Settings:
    """Return application settings loaded from environment variables."""
    # Ensure fresh read from environment if changed
    load_dotenv()
    allowed_id = os.getenv("ALLOWED_USER_ID", "").strip()

    soft_limit_str = os.getenv("LLM_DAILY_SOFT_LIMIT", "50").strip()
    try:
        soft_limit = int(soft_limit_str)
    except ValueError:
        soft_limit = 50

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    provider_env = os.getenv("LLM_PROVIDER", "").strip().lower()

    if provider_env in ("groq", "gemini"):
        provider = provider_env
    else:
        provider = "groq" if groq_key else "gemini"

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_webhook_secret=os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip(),
        gemini_api_key=gemini_key,
        gemini_model=os.getenv("GEMINI_MODEL", "").strip(),
        public_url=os.getenv("PUBLIC_URL", "").strip().rstrip("/"),
        allowed_user_id=allowed_id if allowed_id else None,
        llm_daily_soft_limit=soft_limit,
        llm_provider=provider,
        groq_api_key=groq_key,
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(),
    )
