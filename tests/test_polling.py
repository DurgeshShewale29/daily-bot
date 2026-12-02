"""Tests for shared Telegram message handler."""

import os
import unittest
from unittest.mock import AsyncMock, patch

from app.bot.handlers import START_MESSAGE, handle_telegram_message


class TestSharedMessageHandler(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_missing_sender(self, mock_send):
        message = {"text": "/ping"}
        handled, reason = await handle_telegram_message(message)
        self.assertFalse(handled)
        self.assertEqual(reason, "missing_sender")
        mock_send.assert_not_called()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_unauthorized_user(self, mock_send):
        message = {
            "from": {"id": 99999999},
            "chat": {"id": 99999999},
            "text": "/ping",
        }
        handled, reason = await handle_telegram_message(message)
        self.assertFalse(handled)
        self.assertEqual(reason, "unauthorized")
        mock_send.assert_not_called()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_non_text_message(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
        }
        handled, reason = await handle_telegram_message(message)
        self.assertFalse(handled)
        self.assertEqual(reason, "non_text")
        mock_send.assert_not_called()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_authorized_ping(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/ping",
        }
        handled, reason = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(reason, "/ping")
        mock_send.assert_called_once_with(chat_id=2111118026, text="pong")

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_authorized_start(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/start",
        }
        handled, reason = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(reason, "/start")
        mock_send.assert_called_once_with(chat_id=2111118026, text=START_MESSAGE)

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_authorized_unrecognized(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/help",
        }
        handled, reason = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(reason, "unrecognized")
        mock_send.assert_called_once()
        self.assertIn("Unrecognized command", mock_send.call_args[1]["text"])


if __name__ == "__main__":
    unittest.main()
