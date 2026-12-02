"""Tests for daily career digest generator."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import support  # noqa: F401  (points the resume loader at the committed example)
from app.bot.handlers import handle_telegram_message
from app.db import save_job
from app.digest.digest import generate_daily_digest
from app.jobs.models import JobPosting


class TestDailyDigest(unittest.TestCase):
    def setUp(self):
        self.sample_master = {
            "contact": {"name": "Durgesh", "email": "test@example.com"},
            "skills": {"languages": ["Python", "Java"]},
            "projects": [],
            "experience": [],
            "education": [],
        }

    @patch("app.digest.digest.generate")
    def test_digest_generates_three_sections(self, mock_gen):
        mock_gen.return_value = "Explain cache invalidation mechanisms in Redis clusters."

        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_digest.db"
            with patch("app.db.DB_PATH", test_db):
                job = JobPosting(
                    id="gh:test:1",
                    source="greenhouse",
                    company="Cloudflare",
                    role="Systems Engineer",
                    location="Remote",
                    url="https://jobs.cloudflare.com/1",
                    jd_text="Python and Kubernetes",
                    match_score=80,
                    matched_skills=["Python"],
                    missing_skills=["Kubernetes", "Go"],
                )
                save_job(job)

                digest = generate_daily_digest()
                self.assertIn("DAILY CAREER DIGEST", digest)
                self.assertIn("TOP MATCHED OPENINGS", digest)
                self.assertIn("Systems Engineer — Cloudflare", digest)
                self.assertIn("MARKET DEMAND", digest)
                self.assertIn("Kubernetes", digest)
                self.assertIn("LEARNING NUDGE", digest)
                self.assertIn("Redis clusters", digest)


class TestDigestBotCommand(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import os
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    @patch("app.bot.handlers.generate_daily_digest")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_digest_command_success(self, mock_send, mock_digest):
        mock_digest.return_value = "DAILY DIGEST CONTENT"
        msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/digest",
        }
        handled, status = await handle_telegram_message(msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/digest (success)")
        self.assertEqual(mock_send.call_count, 2)
        self.assertEqual(mock_send.call_args[1]["text"], "DAILY DIGEST CONTENT")


if __name__ == "__main__":
    unittest.main()
