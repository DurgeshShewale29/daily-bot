"""Script to register Telegram webhook with Telegram Bot API."""

import argparse
import sys
from pathlib import Path

# Add project root to sys.path to import app modules
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

import httpx  # noqa: E402
from app.config import get_settings  # noqa: E402


def set_webhook(drop_pending: bool = False) -> None:
    """Register the webhook URL and secret token with Telegram."""
    settings = get_settings()

    if not settings.telegram_bot_token:
        print("Error: TELEGRAM_BOT_TOKEN is not set in .env", file=sys.stderr)
        sys.exit(1)

    if not settings.public_url:
        print("Error: PUBLIC_URL is not set in .env", file=sys.stderr)
        sys.exit(1)

    webhook_url = f"{settings.public_url}/telegram/webhook"
    api_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/setWebhook"

    payload: dict[str, object] = {
        "url": webhook_url,
        "allowed_updates": ["message", "callback_query"],
    }

    if settings.telegram_webhook_secret:
        payload["secret_token"] = settings.telegram_webhook_secret

    if drop_pending:
        payload["drop_pending_updates"] = True

    print(f"Registering webhook: {webhook_url}")
    if settings.telegram_webhook_secret:
        print("Secret token: configured")

    try:
        response = httpx.post(api_url, json=payload, timeout=10.0)
        data = response.json()
        print("Telegram setWebhook response:")
        print(f"  Status code: {response.status_code}")
        print(f"  Response: {data}")
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        print(f"Telegram API error {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
        sys.exit(1)
    except httpx.HTTPError as exc:
        print(f"HTTP request failed: {type(exc).__name__}", file=sys.stderr)
        sys.exit(1)

    # Verify webhook info
    info_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getWebhookInfo"
    try:
        info_resp = httpx.get(info_url, timeout=10.0)
        info_resp.raise_for_status()
        info_data = info_resp.json()
        print("\nCurrent Webhook Info:")
        print(f"  {info_data.get('result', {})}")
    except httpx.HTTPError as exc:
        print(f"Could not fetch webhook info: {exc}", file=sys.stderr)


def get_info() -> None:
    """Fetch and print current Telegram webhook info."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        print("Error: TELEGRAM_BOT_TOKEN is not set in .env", file=sys.stderr)
        sys.exit(1)

    info_url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/getWebhookInfo"
    try:
        info_resp = httpx.get(info_url, timeout=10.0)
        info_resp.raise_for_status()
        print("Current Webhook Info:")
        print(info_resp.json())
    except httpx.HTTPError as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        sys.exit(1)


def delete_webhook() -> None:
    """Remove existing webhook."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        print("Error: TELEGRAM_BOT_TOKEN is not set in .env", file=sys.stderr)
        sys.exit(1)

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/deleteWebhook"
    try:
        resp = httpx.post(url, timeout=10.0)
        resp.raise_for_status()
        print("Webhook deleted:")
        print(resp.json())
    except httpx.HTTPError as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Telegram bot webhook.")
    parser.add_argument(
        "--info",
        action="store_true",
        help="Display current webhook info only",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete the active webhook",
    )
    parser.add_argument(
        "--drop-pending",
        action="store_true",
        help="Drop pending updates when setting webhook",
    )
    args = parser.parse_args()

    if args.info:
        get_info()
    elif args.delete:
        delete_webhook()
    else:
        set_webhook(drop_pending=args.drop_pending)


if __name__ == "__main__":
    main()
