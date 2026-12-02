"""Tests for app/llm.py and /ask command."""

import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.bot.handlers import handle_telegram_message
from app.llm import call_counter, generate


class TestLLM(unittest.TestCase):
    def setUp(self):
        call_counter.reset_for_tests()
        patcher_sleep = patch("time.sleep", return_value=None)
        self.mock_sleep = patcher_sleep.start()
        self.addCleanup(patcher_sleep.stop)

        patcher_dotenv = patch("app.config.load_dotenv", return_value=None)
        self.mock_dotenv = patcher_dotenv.start()
        self.addCleanup(patcher_dotenv.stop)

        os.environ["LLM_PROVIDER"] = "gemini"
        os.environ["GROQ_API_KEY"] = ""
        os.environ["GEMINI_API_KEY"] = "test_key"
        os.environ["GEMINI_MODEL"] = "gemini-3.5-flash-lite"
        os.environ["LLM_DAILY_SOFT_LIMIT"] = "5"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    def test_missing_api_key_raises_error(self):
        os.environ["GEMINI_API_KEY"] = ""
        with self.assertRaises(ValueError) as ctx:
            generate("hello")
        self.assertIn("GEMINI_API_KEY", str(ctx.exception))

    def test_missing_model_raises_error(self):
        os.environ["GEMINI_MODEL"] = ""
        with self.assertRaises(ValueError) as ctx:
            generate("hello")
        self.assertIn("GEMINI_MODEL", str(ctx.exception))

    @patch("httpx.Client.post")
    def test_successful_generate(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "Hello there!"}]
                    }
                }
            ]
        }
        mock_post.return_value = mock_resp

        result = generate("hi")
        self.assertEqual(result, "Hello there!")
        self.assertEqual(call_counter.get_count(), 1)

    @patch("httpx.Client.post")
    def test_retries_on_rate_limit(self, mock_post):
        fail_resp = MagicMock()
        fail_resp.status_code = 429
        fail_resp.headers = {}

        success_resp = MagicMock()
        success_resp.status_code = 200
        success_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "Recovered response"}]
                    }
                }
            ]
        }
        # Fail once, then succeed
        mock_post.side_effect = [fail_resp, success_resp]

        result = generate("test rate limit")
        self.assertEqual(result, "Recovered response")
        self.assertEqual(mock_post.call_count, 2)

    @patch("httpx.Client.post")
    def test_raises_after_max_retries(self, mock_post):
        fail_resp = MagicMock()
        fail_resp.status_code = 429
        fail_resp.headers = {}
        mock_post.return_value = fail_resp

        with self.assertRaises(RuntimeError) as ctx:
            generate("exhaust retries")
        self.assertIn("429", str(ctx.exception))
        self.assertEqual(mock_post.call_count, 4)  # 1 initial + 3 retries

    def test_daily_counter_soft_limit_warning(self):
        with patch("app.llm.logger.warning") as mock_warn, patch("httpx.Client.post") as mock_post:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "candidates": [{"content": {"parts": [{"text": "ok"}]}}]
            }
            mock_post.return_value = mock_resp

            # Soft limit is 5
            for _ in range(5):
                generate("test")
            mock_warn.assert_not_called()

            # 6th call exceeds limit
            generate("test")
            mock_warn.assert_called_once()
            self.assertIn("soft limit exceeded", mock_warn.call_args[0][0])


class TestGroqLLM(unittest.TestCase):
    def setUp(self):
        call_counter.reset_for_tests()
        patcher_sleep = patch("time.sleep", return_value=None)
        self.mock_sleep = patcher_sleep.start()
        self.addCleanup(patcher_sleep.stop)

        patcher_dotenv = patch("app.config.load_dotenv", return_value=None)
        self.mock_dotenv = patcher_dotenv.start()
        self.addCleanup(patcher_dotenv.stop)

        os.environ["LLM_PROVIDER"] = "groq"
        os.environ["GROQ_API_KEY"] = "gsk_test_key"
        os.environ["GROQ_MODEL"] = "llama-3.3-70b-versatile"
        os.environ["GEMINI_API_KEY"] = ""
        os.environ["LLM_DAILY_SOFT_LIMIT"] = "10"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    def test_groq_missing_api_key_raises_error(self):
        os.environ["GROQ_API_KEY"] = ""
        with self.assertRaises(ValueError) as ctx:
            generate("hello")
        self.assertIn("GROQ_API_KEY", str(ctx.exception))

    @patch("httpx.Client.post")
    def test_groq_successful_generate(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "Groq response!"
                    }
                }
            ]
        }
        mock_post.return_value = mock_resp

        result = generate("hi groq")
        self.assertEqual(result, "Groq response!")
        self.assertEqual(call_counter.get_count(), 1)

    @patch("httpx.Client.post")
    def test_groq_retries_on_rate_limit(self, mock_post):
        fail_resp = MagicMock()
        fail_resp.status_code = 429
        fail_resp.headers = {}

        success_resp = MagicMock()
        success_resp.status_code = 200
        success_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "Groq recovered"
                    }
                }
            ]
        }
        mock_post.side_effect = [fail_resp, success_resp]

        result = generate("test groq rate limit")
        self.assertEqual(result, "Groq recovered")
        self.assertEqual(mock_post.call_count, 2)

    @patch("httpx.Client.post")
    def test_groq_fallback_to_gemini_when_groq_fails(self, mock_post):
        os.environ["GEMINI_API_KEY"] = "gemini_key"
        os.environ["GEMINI_MODEL"] = "gemini-2.0-flash"

        groq_fail = MagicMock()
        groq_fail.status_code = 429
        groq_fail.headers = {}

        gemini_success = MagicMock()
        gemini_success.status_code = 200
        gemini_success.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "Gemini fallback response"}]
                    }
                }
            ]
        }

        # Groq fails 4 times (1 + 3 retries), then Gemini succeeds on 1st try
        mock_post.side_effect = [groq_fail, groq_fail, groq_fail, groq_fail, gemini_success]

        result = generate("hello fallback")
        self.assertEqual(result, "Gemini fallback response")


class TestAskCommand(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["ALLOWED_USER_ID"] = "2111118026"
        os.environ["LLM_PROVIDER"] = "gemini"
        os.environ["GEMINI_API_KEY"] = "test_key"
        os.environ["GEMINI_MODEL"] = "gemini-3.5-flash-lite"

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_ask_empty_prompt(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/ask",
        }
        handled, status = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(status, "/ask (empty)")
        mock_send.assert_called_once_with(
            chat_id=2111118026, text="Usage: /ask <your question>"
        )

    @patch("app.bot.handlers.generate")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_ask_successful_response(self, mock_send, mock_gen):
        mock_gen.return_value = "Hello world!"
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/ask say hello",
        }
        handled, status = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(status, "/ask")
        mock_gen.assert_called_once_with("say hello")
        mock_send.assert_called_once_with(chat_id=2111118026, text="Hello world!")

    @patch("app.bot.handlers.generate")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_ask_truncates_long_response(self, mock_send, mock_gen):
        mock_gen.return_value = "A" * 5000
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/ask tell long story",
        }
        handled, status = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(status, "/ask")
        sent_text = mock_send.call_args[1]["text"]
        self.assertLessEqual(len(sent_text), 4096)
        self.assertIn("[truncated]", sent_text)


if __name__ == "__main__":
    unittest.main()
