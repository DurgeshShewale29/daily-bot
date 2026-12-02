"""Tests for /health and /telegram/webhook endpoints."""

import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.main import app


class TestEndpoints(unittest.TestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "fake_bot_token"
        os.environ["TELEGRAM_WEBHOOK_SECRET"] = "test_secret_123"
        os.environ["ALLOWED_USER_ID"] = "999888777"
        self.client = TestClient(app)

    def test_health_returns_plain_ok(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.text, "ok")
        self.assertIn("text/plain", resp.headers["content-type"])

    def test_webhook_rejects_missing_secret_header(self):
        resp = self.client.post("/telegram/webhook", json={"update_id": 1})
        self.assertEqual(resp.status_code, 403)

    def test_webhook_rejects_wrong_secret_header(self):
        resp = self.client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong_secret"},
            json={"update_id": 1},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    def test_webhook_ignores_unauthorized_user(self, mock_send):
        payload = {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "from": {"id": 123456},  # Not 999888777
                "chat": {"id": 123456},
                "text": "/ping",
            },
        }
        resp = self.client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_123"},
            json=payload,
        )
        self.assertEqual(resp.status_code, 200)
        mock_send.assert_not_called()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    def test_webhook_handles_ping_from_allowed_user(self, mock_send):
        payload = {
            "update_id": 2,
            "message": {
                "message_id": 11,
                "from": {"id": 999888777},
                "chat": {"id": 999888777},
                "text": "/ping",
            },
        }
        resp = self.client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_123"},
            json=payload,
        )
        self.assertEqual(resp.status_code, 200)
        mock_send.assert_called_once_with(chat_id=999888777, text="pong")

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    def test_webhook_handles_start_from_allowed_user(self, mock_send):
        payload = {
            "update_id": 3,
            "message": {
                "message_id": 12,
                "from": {"id": 999888777},
                "chat": {"id": 999888777},
                "text": "/start",
            },
        }
        resp = self.client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_123"},
            json=payload,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(mock_send.called)
        self.assertEqual(mock_send.call_args[1]["chat_id"], 999888777)
        self.assertIn("Career assistant", mock_send.call_args[1]["text"])

    @patch("app.main.handle_telegram_update", new_callable=AsyncMock)
    def test_webhook_dispatches_background_task(self, mock_update):
        payload = {
            "update_id": 4,
            "message": {
                "message_id": 13,
                "from": {"id": 999888777},
                "chat": {"id": 999888777},
                "text": "/ping",
            },
        }
        resp = self.client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "test_secret_123"},
            json=payload,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True})
        mock_update.assert_called_once_with(payload)


if __name__ == "__main__":
    unittest.main()
