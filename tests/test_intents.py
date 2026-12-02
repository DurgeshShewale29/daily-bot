"""Tests for typed job commands ("apply to ... at ...", "skip ...") and their safety rules."""

import os
import unittest
from unittest.mock import AsyncMock, patch

import support  # noqa: F401  (points the resume loader at the committed example)
from app.bot.handlers import handle_telegram_message
from app.bot.intents import JobCommand, match_jobs, parse_job_command

SAVED = [
    {"id": "greenhouse:figma:1", "company": "Figma", "role": "Software Engineer Intern (Summer 2027)",
     "url": "https://x/1", "location": "San Francisco, CA", "match_score": 78,
     "matched_skills": ["Python"], "missing_skills": ["Figma"], "status": "discovered"},
    {"id": "lever:palantir:2", "company": "Palantir", "role": "Forward Deployed Software Engineer, New Grad",
     "url": "https://x/2", "location": "New York, NY", "match_score": 83,
     "matched_skills": ["Python"], "missing_skills": [], "status": "discovered"},
    {"id": "greenhouse:scaleai:3", "company": "Scaleai", "role": "Software Engineer - New Grad",
     "url": "https://x/3", "location": "London, UK", "match_score": 83,
     "matched_skills": [], "missing_skills": [], "status": "discovered"},
    {"id": "greenhouse:scaleai:4", "company": "Scaleai", "role": "Software Engineer - New Grad",
     "url": "https://x/4", "location": "San Francisco, CA", "match_score": 83,
     "matched_skills": [], "missing_skills": [], "status": "skipped"},
    {"id": "greenhouse:xyz:5", "company": "XYZ Inc", "role": "Backend Engineer Intern",
     "url": "https://x/5", "location": "Remote", "match_score": 70,
     "matched_skills": [], "missing_skills": [], "status": "discovered"},
]


class TestParseJobCommand(unittest.TestCase):
    def test_role_at_company(self):
        cmd = parse_job_command("apply to software engineer intern at figma")
        self.assertEqual(cmd, JobCommand("apply", "figma", "software engineer intern"))

    def test_company_for_role(self):
        cmd = parse_job_command("apply in xyz company for xyz role")
        self.assertEqual(cmd, JobCommand("apply", "xyz company", "xyz role"))

    def test_at_company_for_role(self):
        cmd = parse_job_command("apply at Palantir for forward deployed engineer")
        self.assertEqual(cmd, JobCommand("apply", "Palantir", "forward deployed engineer"))

    def test_company_only(self):
        self.assertEqual(parse_job_command("apply at Palantir"), JobCommand("apply", "Palantir", None))

    def test_skip_variants(self):
        self.assertEqual(parse_job_command("skip Figma"), JobCommand("skip", "Figma", None))
        self.assertEqual(parse_job_command("Reject Scale AI"), JobCommand("skip", "Scale AI", None))

    def test_extra_whitespace_and_trailing_punctuation(self):
        cmd = parse_job_command("  apply   to  Software Engineer  at  Figma. ")
        self.assertEqual(cmd, JobCommand("apply", "Figma", "Software Engineer"))

    def test_not_a_command(self):
        for text in ["hello there", "what jobs are good", "applying is hard", "apply", "skip", "/jobs"]:
            self.assertIsNone(parse_job_command(text), text)


class TestMatchJobs(unittest.TestCase):
    def test_company_name_variants_match(self):
        self.assertEqual([j["id"] for j in match_jobs(SAVED, "Scale AI", None)], ["greenhouse:scaleai:3"])
        self.assertEqual([j["id"] for j in match_jobs(SAVED, "xyz company", None)], ["greenhouse:xyz:5"])

    def test_role_words_match_in_any_order_and_with_word_stems(self):
        found = match_jobs(SAVED, "figma", "intern software engineer")
        self.assertEqual([j["id"] for j in found], ["greenhouse:figma:1"])
        found = match_jobs(SAVED, "palantir", "software engineer")
        self.assertEqual(len(found), 1)
        # A role word that is not in the title does not match
        self.assertEqual(match_jobs(SAVED, "palantir", "data scientist"), [])

    def test_skipped_jobs_are_not_matched(self):
        self.assertEqual(match_jobs(SAVED, "scaleai", "new grad")[0]["location"], "London, UK")
        self.assertEqual(len(match_jobs(SAVED, "scale ai", "new grad")), 1)

    def test_short_company_does_not_match_inside_other_names(self):
        self.assertEqual(match_jobs(SAVED, "app", None), [])

    def test_no_match(self):
        self.assertEqual(match_jobs(SAVED, "Nonexistent Corp", None), [])


class TestTypedCommandsInBot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"

    def _msg(self, text: str) -> dict:
        return {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": text}

    @patch("app.bot.handlers.get_recent_jobs", return_value=SAVED)
    @patch("app.bot.handlers._process_tailor_jd", new_callable=AsyncMock)
    @patch("app.bot.handlers.update_job_status")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_apply_shows_card_and_never_approves_or_tailors(
        self, mock_send, mock_status, mock_tailor, _recent
    ):
        handled, status = await handle_telegram_message(self._msg("apply to software engineer intern at figma"))
        self.assertTrue(handled)
        self.assertEqual(status, "apply (card)")
        # The card carries the same Apply button as /jobs. Approval is still the tap.
        card_call = mock_send.call_args_list[-1][1]
        self.assertEqual(card_call["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "apply:greenhouse:figma:1")
        # Nothing is approved, tailored, or submitted on a typed command.
        mock_status.assert_not_called()
        mock_tailor.assert_not_called()

    @patch("app.bot.handlers.get_recent_jobs", return_value=SAVED)
    @patch("app.bot.handlers.update_job_status")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_no_match_says_so_and_changes_nothing(self, mock_send, mock_status, _recent):
        _, status = await handle_telegram_message(self._msg("apply to backend intern at Nonexistent Corp"))
        self.assertEqual(status, "apply (no match)")
        self.assertIn("No saved role matches", mock_send.call_args[1]["text"])
        mock_status.assert_not_called()

    @patch("app.bot.handlers.get_recent_jobs", return_value=SAVED)
    @patch("app.bot.handlers.update_job_status")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_skip_single_match_marks_skipped(self, mock_send, mock_status, _recent):
        _, status = await handle_telegram_message(self._msg("skip Palantir"))
        self.assertEqual(status, "skip")
        mock_status.assert_called_once_with("lever:palantir:2", "skipped")

    @patch("app.bot.handlers.get_recent_jobs", return_value=SAVED)
    @patch("app.bot.handlers.update_job_status")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_skip_ambiguous_match_changes_nothing(self, mock_send, mock_status, _recent):
        # Two open Scale AI roles would need a role name, so nothing is skipped.
        extra = dict(SAVED[2], id="greenhouse:scaleai:9", location="Remote")
        with patch("app.bot.handlers.get_recent_jobs", return_value=SAVED + [extra]):
            _, status = await handle_telegram_message(self._msg("skip Scale AI"))
        self.assertEqual(status, "skip (ambiguous)")
        mock_status.assert_not_called()

    @patch("app.bot.handlers.get_recent_jobs", return_value=SAVED)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_long_pasted_jd_is_not_read_as_a_command(self, mock_send, _recent):
        jd = "apply to Figma at " + ("requirements responsibilities python " * 20)
        _, status = await handle_telegram_message(self._msg(jd))
        self.assertNotIn("apply (", status)


if __name__ == "__main__":
    unittest.main()
