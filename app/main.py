"""Main application entry point."""

import hmac
from typing import Any
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import PlainTextResponse

from app.bot.handlers import handle_telegram_update
from app.config import get_settings

app = FastAPI()


@app.get("/health", response_class=PlainTextResponse)
def health() -> str:
    """Instant health check endpoint that does no external work."""
    return "ok"


@app.get("/", response_class=PlainTextResponse)
def root() -> str:
    """Root endpoint returning ok."""
    return "ok"


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_telegram_bot_api_secret_token: str | None = Header(
        default=None,
        alias="X-Telegram-Bot-Api-Secret-Token",
    ),
) -> dict[str, bool]:
    """Receive Telegram webhook updates after verifying secret token."""
    settings = get_settings()
    expected_secret = settings.telegram_webhook_secret

    if not expected_secret or not x_telegram_bot_api_secret_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Missing or unconfigured secret token",
        )

    if not hmac.compare_digest(x_telegram_bot_api_secret_token, expected_secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Invalid secret token",
        )

    try:
        update: dict[str, Any] = await request.json()
    except Exception:
        # Return 200 to acknowledge malformed body so Telegram stops retrying
        return {"ok": False}

    background_tasks.add_task(handle_telegram_update, update)
    return {"ok": True}
