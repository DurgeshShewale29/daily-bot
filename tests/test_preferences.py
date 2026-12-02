"""Tests for the job preference profile (data/job_preferences.json)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (points the resume loader at the committed example)
from app.jobs import preferences
from app.jobs.fetcher import DiscoveryStats, _keep_posting, discover_and_screen_jobs
from app.jobs.models import JobPosting
from app.jobs.preferences import DEFAULT_MIN_FIT_SCORE, JobPreferences, load_preferences
from app.resume.tailor import validate_jd_text

VALID_JD = (
    "Job Title: Software Engineer\n"
    "Requirements: We are seeking a candidate with experience in Python and PostgreSQL.\n"
    "Responsibilities: Build REST APIs and microservices. Required skills: Python, PostgreSQL, Git."
)


def _write(tmpdir: str, content: str) -> Path:
    path = Path(tmpdir) / "job_preferences.json"
    path.write_text(content, encoding="utf-8")
    return path


class TestLoadPreferences(unittest.TestCase):
    def test_missing_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = load_preferences(Path(tmp) / "absent.json")
        self.assertEqual(prefs, JobPreferences())
        self.assertEqual(prefs.min_fit_score, DEFAULT_MIN_FIT_SCORE)

    def test_valid_file_is_read_and_keywords_lowercased(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, json.dumps({"min_fit_score": 70, "exclude_title_keywords": [" Sales ", "Clearance"]}))
            prefs = load_preferences(path)
        self.assertEqual(prefs.min_fit_score, 70)
        self.assertEqual(prefs.exclude_title_keywords, ("sales", "clearance"))

    def test_example_file_is_valid(self):
        prefs = load_preferences(Path("data/job_preferences.example.json"))
        self.assertEqual(prefs.min_fit_score, 60)

    def test_bad_min_fit_score_is_rejected_with_clear_message(self):
        for bad in ['{"min_fit_score": 150}', '{"min_fit_score": "60"}', '{"min_fit_score": true}']:
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError) as ctx:
                    load_preferences(_write(tmp, bad))
                self.assertIn("min_fit_score", str(ctx.exception))
                self.assertIn("0 to 100", str(ctx.exception))

    def test_bad_exclude_list_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                load_preferences(_write(tmp, '{"exclude_title_keywords": "sales"}'))
        self.assertIn("exclude_title_keywords", str(ctx.exception))

    def test_invalid_json_names_the_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as ctx:
                load_preferences(_write(tmp, '{\n  "min_fit_score": 60,\n}'))
        self.assertIn("not valid JSON", str(ctx.exception))
        self.assertIn("line", str(ctx.exception))

    def test_top_level_must_be_an_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                load_preferences(_write(tmp, "[60]"))


class TestExcludeFilter(unittest.TestCase):
    def test_excluded_word_drops_an_otherwise_matching_title(self):
        self.assertTrue(_keep_posting("Software Engineer Intern", "Remote", ()))
        self.assertFalse(_keep_posting("Software Engineer Intern, Sales Engineering", "Remote", ("sales",)))

    def test_whole_word_only(self):
        # Excluding "sale" must not drop "Wholesale Software Engineer", but still drops "Sales Engineer"
        self.assertTrue(_keep_posting("Wholesale Software Engineer", "Remote", ("sale",)))
        self.assertFalse(_keep_posting("Sales Software Engineer", "Remote", ("sale",)))


class TestPreferencesInDiscovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import os
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"
        delay = patch("app.jobs.fetcher.LEVER_CRAWL_DELAY_SECONDS", 0)
        delay.start()
        self.addCleanup(delay.stop)

    def _job(self, job_id: str, role: str) -> JobPosting:
        return JobPosting(
            id=job_id, source="greenhouse", company="Testco", role=role,
            location="Remote", url=f"https://jobs/{job_id}", jd_text=VALID_JD,
        )

    async def _run(self, prefs_json: str):
        with tempfile.TemporaryDirectory() as tmp:
            prefs_path = _write(tmp, prefs_json)
            with patch.object(preferences, "PREFERENCES_PATH", prefs_path), \
                 patch("app.jobs.fetcher.get_target_boards", return_value=(["b1"], [])), \
                 patch("app.jobs.fetcher.fetch_greenhouse_jobs") as mock_gh, \
                 patch("app.db.DB_PATH", Path(tmp) / "t.db"):
                mock_gh.return_value = [
                    self._job("gh:1", "Software Engineer"),
                    self._job("gh:2", "Software Engineer, Sales"),
                ]
                failed: list[str] = []
                stats = DiscoveryStats()
                results = await discover_and_screen_jobs(limit=10, failed_boards=failed, stats=stats)
                return results, stats

    async def test_profile_exclude_keyword_removes_roles(self):
        results, stats = await self._run('{"exclude_title_keywords": ["sales"]}')
        self.assertEqual([j.id for j in results], ["gh:1"])
        self.assertEqual(stats.candidates, 1)

    async def test_profile_min_fit_score_raises_the_bar(self):
        # The test JD scores about 80. A bar of 95 keeps nothing, but the roles are still scored.
        results, stats = await self._run('{"min_fit_score": 95}')
        self.assertEqual(results, [])
        self.assertGreater(stats.scored, 0)
        self.assertEqual(stats.qualifying, 0)

    async def test_invalid_profile_fails_loudly(self):
        with self.assertRaises(ValueError):
            await self._run('{"min_fit_score": 500}')

    def test_test_jd_really_is_valid(self):
        from app.resume.tailor import load_master_resume
        is_valid, *_ = validate_jd_text(VALID_JD, master=load_master_resume())
        self.assertTrue(is_valid)


if __name__ == "__main__":
    unittest.main()
