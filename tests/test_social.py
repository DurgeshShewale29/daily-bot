"""Tests for social media post drafting and approval."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (points the resume loader at the committed example)
from app.bot.handlers import handle_telegram_callback, handle_telegram_message
from app.db import get_social_draft, save_social_draft
from app.social.drafter import draft_project_post


class TestSocialDrafter(unittest.TestCase):
    @patch("app.social.drafter.generate")
    def test_draft_project_post_success(self, mock_gen):
        mock_gen.return_value = "Built a distributed task scheduler handling 500 tasks per minute."
        post = draft_project_post("Distributed Task Scheduler")
        self.assertEqual(post, "Built a distributed task scheduler handling 500 tasks per minute.")
        mock_gen.assert_called_once()
        prompt_arg = mock_gen.call_args[0][0]
        self.assertIn("Distributed Task Scheduler", prompt_arg)
        self.assertIn("WRITING CONSTRAINTS", prompt_arg.upper())

    def test_draft_nonexistent_project_raises_error(self):
        with self.assertRaises(ValueError) as ctx:
            draft_project_post("Nonexistent Project XYZ")
        self.assertIn("not found", str(ctx.exception).lower())


class TestSocialBotCommands(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    @patch("app.bot.handlers.draft_project_post")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_draft_command_presents_preview(self, mock_send, mock_draft):
        mock_draft.return_value = "Engineered offline OCR digitization platform."

        msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/draft LogDigitizer",
        }
        handled, status = await handle_telegram_message(msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/draft (success)")
        self.assertEqual(mock_send.call_count, 2)

        card_call = mock_send.call_args[1]
        self.assertIn("Technical Post Draft", card_call["text"])
        self.assertIn("reply_markup", card_call)

    @patch("app.bot.handlers.answer_telegram_callback", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_callback_approve_draft(self, mock_send, mock_ans):
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_social.db"
            with patch("app.db.DB_PATH", test_db):
                draft_id = save_social_draft("Spark AI", "Built in-browser IDE with WebContainers.")

                cb = {
                    "id": "cq_social_1",
                    "from": {"id": 2111118026},
                    "data": f"draft_approve:{draft_id}",
                    "message": {"chat": {"id": 2111118026}},
                }
                handled, status = await handle_telegram_callback(cb)
                self.assertTrue(handled)
                self.assertEqual(status, "draft (approved)")

                saved = get_social_draft(draft_id)
                self.assertEqual(saved["status"], "approved")
                mock_send.assert_called_once()
                self.assertIn("approved", mock_send.call_args[1]["text"].lower())


if __name__ == "__main__":
    unittest.main()
