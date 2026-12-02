"""Run the Telegram bot in local polling mode without requiring tunnels or public URLs."""

import asyncio
import sys
from pathlib import Path

# Add project root to sys.path so app modules can be imported
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

import httpx  # noqa: E402
from app.bot.handlers import handle_telegram_update  # noqa: E402
from app.config import get_settings  # noqa: E402


def log(msg: str) -> None:
    """Print message and flush immediately for real-time visibility."""
    print(msg, flush=True)


async def run_polling() -> None:
    """Run long polling loop against Telegram Bot API."""
    settings = get_settings()
    token = settings.telegram_bot_token

    if not token:
        print("Error: TELEGRAM_BOT_TOKEN is not set in .env", file=sys.stderr, flush=True)
        sys.exit(1)

    base_url = f"https://api.telegram.org/bot{token}"

    # Use HTTP client timeout longer than the Telegram long-polling timeout (30s)
    async with httpx.AsyncClient(timeout=45.0) as client:
        # 1. Clear any active webhook before polling (getUpdates fails if webhook is active)
        log("[polling] Clearing active webhook...")
        try:
            del_resp = await client.post(
                f"{base_url}/deleteWebhook",
                json={"drop_pending_updates": False},
            )
            del_resp.raise_for_status()
            del_data = del_resp.json()
            log(f"[polling] Webhook status: {del_data.get('description', 'Cleared')}")
        except httpx.HTTPError as exc:
            print(f"[polling] Failed to delete webhook: {type(exc).__name__}", file=sys.stderr, flush=True)
            sys.exit(1)

        allowed_info = settings.allowed_user_id or "NONE (all messages will be ignored)"
        log(f"[polling] ALLOWED_USER_ID: {allowed_info}")
        log("[polling] Bot is polling for updates (timeout=30s). Press Ctrl+C to stop.\n")

        offset: int | None = None

        while True:
            params: dict[str, object] = {
                "timeout": 30,
                "allowed_updates": ["message", "callback_query"],
            }
            if offset is not None:
                params["offset"] = offset

            try:
                resp = await client.get(f"{base_url}/getUpdates", params=params)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPError as exc:
                log(f"[polling] Network error during getUpdates: {type(exc).__name__}. Retrying in 5 seconds...")
                await asyncio.sleep(5)
                continue

            updates = data.get("result", [])
            for update in updates:
                # Advance offset immediately so updates are not re-processed
                offset = update["update_id"] + 1

                log(f"[polling] Incoming update {update['update_id']}")

                try:
                    await handle_telegram_update(update)
                except Exception as exc:
                    log(f"[polling] Error handling update {update['update_id']}: {type(exc).__name__}")


def main() -> None:
    try:
        asyncio.run(run_polling())
    except (KeyboardInterrupt, SystemExit):
        log("\n[polling] Polling stopped cleanly.")


if __name__ == "__main__":
    main()
