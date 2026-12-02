"""Tests for Greenhouse and Lever job fetchers, screening, and /jobs command."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import support  # noqa: F401  (points the resume loader at the committed example)

from app.bot.handlers import handle_telegram_message
from app.db import DB_PATH, get_job, is_job_stored, save_job
from app.jobs.fetcher import DiscoveryStats, discover_and_screen_jobs, is_role_matching
from app.jobs.greenhouse import fetch_greenhouse_jobs
from app.jobs.html_utils import strip_html_tags
from app.jobs.lever import fetch_lever_jobs
from app.jobs.models import BoardFetchError, JobPosting
from app.resume.tailor import EXAMPLE_RESUME_PATH, load_master_resume


class TestJobFetchingAndScreening(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"
        # Tests must not really wait out Lever's 1 second crawl delay.
        delay_patch = patch("app.jobs.fetcher.LEVER_CRAWL_DELAY_SECONDS", 0)
        delay_patch.start()
        self.addCleanup(delay_patch.stop)
        # Use the committed example resume, not the private data/master_resume.json.
        # Otherwise the tests depend on personal data, and CI cannot run them.
        master_patch = patch(
            "app.jobs.fetcher.load_master_resume",
            side_effect=lambda path=None: load_master_resume(EXAMPLE_RESUME_PATH),
        )
        master_patch.start()
        self.addCleanup(master_patch.stop)

    def test_strip_html_tags(self):
        html_sample = (
            "<p>We are hiring a <strong>Python Developer</strong>!</p>"
            "<ul><li>FastAPI &amp; PostgreSQL</li><li>Docker &lt;containers&gt;</li></ul>"
        )
        text = strip_html_tags(html_sample)
        self.assertNotIn("<p>", text)
        self.assertNotIn("<strong>", text)
        self.assertNotIn("<ul>", text)
        self.assertIn("Python Developer", text)
        self.assertIn("FastAPI & PostgreSQL", text)
        self.assertIn("Docker <containers>", text)

    def test_is_role_matching(self):
        # Target roles
        self.assertTrue(is_role_matching("Software Engineer"))
        self.assertTrue(is_role_matching("Junior Backend Developer"))
        self.assertTrue(is_role_matching("Full Stack Intern"))
        self.assertTrue(is_role_matching("Python Developer"))
        self.assertTrue(is_role_matching("AI Engineer"))
        self.assertTrue(is_role_matching("Graduate Software Engineer"))

        # Excluded senior / management roles
        self.assertFalse(is_role_matching("Senior Software Engineer"))
        self.assertFalse(is_role_matching("Principal Developer"))
        self.assertFalse(is_role_matching("Engineering Manager"))
        self.assertFalse(is_role_matching("Staff Software Engineer"))
        self.assertFalse(is_role_matching("VP of Engineering"))
        self.assertFalse(is_role_matching("Director of Infrastructure"))

        # Whole-word matching: short keywords must not hit inside other words
        self.assertFalse(is_role_matching("Retail Sales Training Specialist"))
        self.assertFalse(is_role_matching("Internal Tools Analyst"))
        self.assertFalse(is_role_matching("Software Engineer II (Full-Stack)"))
        self.assertTrue(is_role_matching("Software Engineer I"))
        self.assertTrue(is_role_matching("Software Engineering Intern"))
        self.assertTrue(is_role_matching("Associate Software Engineer"))

        # "Intern" or "Associate" alone is not an engineering role
        self.assertFalse(is_role_matching("Internal Audit Intern"))
        self.assertFalse(is_role_matching("Research Associate, Biology"))
        self.assertFalse(is_role_matching("Associate Account Executive"))
        self.assertFalse(is_role_matching("Summer Internship - Marketing"))

        # Engineering titles that are not software roles
        self.assertFalse(is_role_matching("Solutions Engineer Intern"))
        self.assertFalse(is_role_matching("Mechanical Engineer"))
        self.assertFalse(is_role_matching("Hardware Engineer, Graduate"))

    def test_is_location_matching(self):
        from app.jobs.locations import is_location_matching

        for ok in [
            "Bengaluru, India",
            "Pune, IN",
            "Tokyo, Japan",
            "London, UK",
            "San Francisco, CA",
            "Menlo Park, CA",
            "Remote - US",
            "New York City",
            "Remote",
            "",
            "Washington, D.C.",
            # Several locations: one qualifying location is enough
            "Toronto, Canada | London, UK",
            "Berlin, Germany; Bengaluru, India",
        ]:
            self.assertTrue(is_location_matching(ok), ok)

        for bad in [
            "Berlin, Germany",
            "Remote - Germany",
            "Sydney, Australia",
            "Toronto, Canada",
            "Singapore",
            "Dublin, Ireland",
            # City names that also exist outside the four regions
            "London, Ontario, Canada",
            "Toronto, CA",
            # "usa" inside another word must not match
            "Lusaka, Zambia",
            "Tel Aviv, IL",
        ]:
            self.assertFalse(is_location_matching(bad), bad)

    @patch("httpx.AsyncClient.get")
    async def test_fetch_greenhouse_jobs_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "jobs": [
                {
                    "id": 1001,
                    "title": "Software Engineer - Backend",
                    "location": {"name": "Remote"},
                    "absolute_url": "https://boards.greenhouse.io/testboard/jobs/1001",
                    "content": "<p>Build scalable services with Python and SQL.</p>",
                }
            ]
        }
        mock_get.return_value = mock_resp

        postings = await fetch_greenhouse_jobs("testboard")
        self.assertEqual(len(postings), 1)
        j = postings[0]
        self.assertEqual(j.id, "greenhouse:testboard:1001")
        self.assertEqual(j.source, "greenhouse")
        self.assertEqual(j.company, "Testboard")
        self.assertEqual(j.role, "Software Engineer - Backend")
        self.assertEqual(j.location, "Remote")
        self.assertIn("Python and SQL", j.jd_text)

    @patch("httpx.AsyncClient.get")
    async def test_fetch_greenhouse_jobs_404_handled_gracefully(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_get.return_value = mock_resp

        # A missing board is reported, not silently treated as "no jobs"
        with self.assertRaises(BoardFetchError) as ctx:
            await fetch_greenhouse_jobs("nonexistent_board")
        self.assertIn("nonexistent_board", str(ctx.exception))
        self.assertIn("404", str(ctx.exception))

    @patch("app.jobs.http_utils.asyncio.sleep", new_callable=AsyncMock)
    @patch("httpx.AsyncClient.get")
    async def test_fetch_retries_once_then_reports_timeout(self, mock_get, mock_sleep):
        import httpx

        mock_get.side_effect = httpx.ReadTimeout("slow")
        with self.assertRaises(BoardFetchError) as ctx:
            await fetch_lever_jobs("slowsite")
        self.assertEqual(mock_get.call_count, 2)  # first try + one retry
        self.assertIn("slowsite: ReadTimeout", str(ctx.exception))

    @patch("httpx.AsyncClient.get")
    async def test_fetch_drops_rejected_postings_before_cleaning_descriptions(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "jobs": [
                {"id": 1, "title": "Software Engineer", "location": {"name": "Pune, India"},
                 "absolute_url": "https://x/1", "content": "<p>Python</p>"},
                {"id": 2, "title": "Software Engineer", "location": {"name": "Berlin, Germany"},
                 "absolute_url": "https://x/2", "content": "<p>Python</p>"},
                {"id": 3, "title": "Software Engineer", "location": {},
                 "absolute_url": "https://x/3", "content": "<p>Python</p>"},
            ]
        }
        mock_get.return_value = mock_resp

        from app.jobs.locations import is_location_matching

        with patch("app.jobs.greenhouse.strip_html_tags", wraps=strip_html_tags) as spy:
            postings = await fetch_greenhouse_jobs(
                "testboard", keep=lambda title, loc: is_location_matching(loc)
            )
        self.assertEqual([p.id for p in postings], ["greenhouse:testboard:1", "greenhouse:testboard:3"])
        self.assertEqual(spy.call_count, 2)  # the Berlin posting was never cleaned
        # A missing location stays empty instead of becoming "Remote"
        self.assertEqual(postings[1].location, "")

    @patch("httpx.AsyncClient.get")
    async def test_fetch_lever_jobs_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = [
            {
                "id": "abc-123",
                "text": "Full Stack Developer",
                "categories": {"location": "Bengaluru, India"},
                "hostedUrl": "https://jobs.lever.co/testsitedev/abc-123",
                "descriptionPlain": "Develop web applications.",
                "lists": [
                    {
                        "text": "Requirements",
                        "content": "<li>Proficiency in Python and React.</li>",
                    }
                ],
            }
        ]
        mock_get.return_value = mock_resp

        postings = await fetch_lever_jobs("testsitedev")
        self.assertEqual(len(postings), 1)
        j = postings[0]
        self.assertEqual(j.id, "lever:testsitedev:abc-123")
        self.assertEqual(j.source, "lever")
        self.assertEqual(j.role, "Full Stack Developer")
        self.assertEqual(j.location, "Bengaluru, India")
        self.assertIn("Develop web applications", j.jd_text)
        self.assertIn("Python and React", j.jd_text)

    def test_job_database_persistence_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_jobs.db"
            with patch("app.db.DB_PATH", test_db):
                job = JobPosting(
                    id="greenhouse:acme:505",
                    source="greenhouse",
                    company="Acme",
                    role="Software Engineer",
                    location="Remote",
                    url="https://jobs.acme.com/505",
                    jd_text="Requirements include Python and PostgreSQL. 1 year experience.",
                    match_score=85,
                    matched_skills=["Python", "PostgreSQL"],
                    missing_skills=["Rust"],
                )
                self.assertFalse(is_job_stored(job.id))
                first_insert = save_job(job)
                self.assertTrue(first_insert)
                self.assertTrue(is_job_stored(job.id))

                # Second insert must be idempotent (returns False and doesn't crash)
                second_insert = save_job(job)
                self.assertFalse(second_insert)

                retrieved = get_job(job.id)
                self.assertIsNotNone(retrieved)
                self.assertEqual(retrieved["role"], "Software Engineer")
                self.assertEqual(retrieved["match_score"], 85)
                self.assertEqual(retrieved["matched_skills"], ["Python", "PostgreSQL"])

    @patch("app.jobs.fetcher.fetch_greenhouse_jobs")
    @patch("app.jobs.fetcher.fetch_lever_jobs")
    async def test_discover_and_screen_jobs_ranking_and_capping(
        self, mock_lever, mock_gh
    ):
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_screening.db"
            with patch("app.db.DB_PATH", test_db):
                valid_high_match_jd = (
                    "Job Title: Software Engineer\n"
                    "Requirements: We are seeking a candidate with experience in Python and PostgreSQL.\n"
                    "Responsibilities: Build REST APIs and microservices. Required skills: Python, PostgreSQL, Git."
                )
                valid_mid_match_jd = (
                    "Job Title: Python Developer\n"
                    "Requirements: Minimum 1 year experience. Responsibilities: Scripting.\n"
                    "Required skills: Python, Kubernetes, Go, Rust."
                )

                job1 = JobPosting(
                    id="greenhouse:comp1:1",
                    source="greenhouse",
                    company="Comp1",
                    role="Software Engineer",
                    location="Remote",
                    url="https://jobs/1",
                    jd_text=valid_high_match_jd,
                )
                job2 = JobPosting(
                    id="lever:comp2:2",
                    source="lever",
                    company="Comp2",
                    role="Junior Python Developer",
                    location="Remote",
                    url="https://jobs/2",
                    jd_text=valid_mid_match_jd,
                )

                mock_gh.return_value = [job1]
                mock_lever.return_value = [job2]

                stats = DiscoveryStats()
                results = await discover_and_screen_jobs(limit=10, stats=stats)
                # job2 names Kubernetes, Go and Rust, which the resume lacks: below the bar
                self.assertEqual([j.id for j in results], ["greenhouse:comp1:1"])
                self.assertEqual(stats.scored, 2)
                self.assertEqual(stats.qualifying, 1)
                self.assertFalse(is_job_stored(job2.id))
                self.assertTrue(is_job_stored(job1.id))

                # Running again should find 0 new qualifying jobs (idempotent)
                second_run = await discover_and_screen_jobs(limit=10)
                self.assertEqual(len(second_run), 0)

    VALID_JD = (
        "Job Title: Software Engineer\n"
        "Requirements: We are seeking a candidate with experience in Python and PostgreSQL.\n"
        "Responsibilities: Build REST APIs and microservices. Required skills: Python, PostgreSQL, Git."
    )

    def _job(self, job_id: str, role: str, location: str) -> JobPosting:
        return JobPosting(
            id=job_id,
            source="greenhouse",
            company="Testco",
            role=role,
            location=location,
            url=f"https://jobs/{job_id}",
            jd_text=self.VALID_JD,
        )

    @patch("app.jobs.fetcher.get_target_boards", return_value=(["b1"], []))
    @patch("app.jobs.fetcher.fetch_greenhouse_jobs")
    async def test_discover_filters_out_other_locations_and_roles(self, mock_gh, _boards):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("app.db.DB_PATH", Path(tmpdir) / "t.db"):
                mock_gh.return_value = [
                    self._job("gh:t:1", "Software Engineer", "Pune, India"),
                    self._job("gh:t:2", "Software Engineer", "Berlin, Germany"),
                    self._job("gh:t:3", "Internal Audit Intern", "London, UK"),
                    self._job("gh:t:4", "Software Engineer II", "Tokyo, Japan"),
                ]
                results = await discover_and_screen_jobs(limit=10)
                self.assertEqual([j.id for j in results], ["gh:t:1"])

    @patch("app.jobs.fetcher.LEVER_CRAWL_DELAY_SECONDS", 0)
    @patch("app.jobs.fetcher.get_target_boards", return_value=(["good", "gone"], ["slow"]))
    @patch("app.jobs.fetcher.fetch_lever_jobs")
    @patch("app.jobs.fetcher.fetch_greenhouse_jobs")
    async def test_discover_reports_failed_boards_and_keeps_going(
        self, mock_gh, mock_lever, _boards
    ):
        async def fake_gh(board, client=None, keep=None):
            if board == "gone":
                raise BoardFetchError("gone", "board not found (404)")
            return [self._job("gh:good:1", "Software Engineer", "Remote")]

        mock_gh.side_effect = fake_gh
        mock_lever.side_effect = BoardFetchError("slow", "ReadTimeout")

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("app.db.DB_PATH", Path(tmpdir) / "t.db"):
                failed: list[str] = []
                results = await discover_and_screen_jobs(limit=10, failed_boards=failed)
                self.assertEqual([j.id for j in results], ["gh:good:1"])
                self.assertCountEqual(
                    failed, ["gone: board not found (404)", "slow: ReadTimeout"]
                )

    @patch("app.jobs.fetcher.MAX_JOBS_TO_SCORE", 2)
    @patch("app.jobs.fetcher.get_target_boards", return_value=(["b1"], []))
    @patch("app.jobs.fetcher.fetch_greenhouse_jobs")
    async def test_discover_scores_entry_level_titles_first_within_cap(self, mock_gh, _boards):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("app.db.DB_PATH", Path(tmpdir) / "t.db"):
                mock_gh.return_value = [
                    self._job("gh:t:1", "Software Engineer, Payments", "Remote"),
                    self._job("gh:t:2", "Software Engineer, Search", "Remote"),
                    self._job("gh:t:3", "Software Engineering Intern", "Remote"),
                    self._job("gh:t:4", "Graduate Software Engineer", "Remote"),
                ]
                results = await discover_and_screen_jobs(limit=10)
                # Only 2 jobs are scored, and they are the two entry-level titles
                self.assertCountEqual([j.id for j in results], ["gh:t:3", "gh:t:4"])

    @patch("app.jobs.fetcher.get_target_boards", return_value=(["b1"], []))
    @patch("app.jobs.fetcher.fetch_greenhouse_jobs")
    async def test_discover_does_not_block_the_event_loop(self, mock_gh, _boards):
        import asyncio
        import time

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("app.db.DB_PATH", Path(tmpdir) / "t.db"):
                mock_gh.return_value = [self._job("gh:t:1", "Software Engineer", "Remote")]

                def slow_screen(*args, **kwargs):
                    time.sleep(0.5)  # stands in for ~150 scored jobs
                    return []

                ticks = 0

                async def ticker():
                    nonlocal ticks
                    while True:
                        await asyncio.sleep(0.05)
                        ticks += 1

                task = asyncio.create_task(ticker())
                with patch("app.jobs.fetcher._screen_and_save", side_effect=slow_screen):
                    await discover_and_screen_jobs(limit=10)
                task.cancel()
                # A blocked loop records about 0 ticks during the 0.5s call. Keep the
                # bar low so a slow CI machine does not make this flaky.
                self.assertGreaterEqual(ticks, 3)

    @patch("app.bot.handlers.discover_and_screen_jobs")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_jobs_command_tells_user_about_failed_boards(self, mock_send, mock_discover):
        async def fake_discover(limit=10, master_resume_path=None, failed_boards=None, stats=None):
            failed_boards.extend(["paytm: ReadTimeout", "cred: ReadTimeout"])
            return [self._job("greenhouse:t:1", "Software Engineer", "")]

        mock_discover.side_effect = fake_discover
        msg = {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/jobs"}
        handled, status = await handle_telegram_message(msg)
        self.assertEqual(status, "/jobs (success)")

        texts = [c[1]["text"] for c in mock_send.call_args_list]
        # Card for a job with no location says so instead of guessing
        self.assertTrue(any("(location not listed)" in t for t in texts))
        # Last message names the boards that failed
        self.assertIn("2 board(s) could not be fetched", texts[-1])
        self.assertIn("paytm: ReadTimeout", texts[-1])

    @patch("app.bot.handlers.discover_and_screen_jobs")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_jobs_command_empty_result_still_mentions_failed_boards(
        self, mock_send, mock_discover
    ):
        async def fake_discover(limit=10, master_resume_path=None, failed_boards=None, stats=None):
            failed_boards.append("paytm: ReadTimeout")
            return []

        mock_discover.side_effect = fake_discover
        msg = {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/jobs"}
        _, status = await handle_telegram_message(msg)
        self.assertEqual(status, "/jobs (empty)")
        self.assertIn("paytm: ReadTimeout", mock_send.call_args[1]["text"])

    @patch("app.bot.handlers.discover_and_screen_jobs")
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_jobs_telegram_command_success(self, mock_send, mock_discover):
        mock_job = JobPosting(
            id="greenhouse:cloudflare:999",
            source="greenhouse",
            company="Cloudflare",
            role="Software Engineer - Systems",
            location="Remote",
            url="https://boards.greenhouse.io/cloudflare/jobs/999",
            jd_text="System software development",
            match_score=84,
            matched_skills=["Python", "Go", "Docker"],
            missing_skills=["Rust"],
        )
        mock_discover.return_value = [mock_job]

        msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/jobs",
        }
        handled, status = await handle_telegram_message(msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/jobs (success)")
        self.assertEqual(mock_send.call_count, 3)  # 1 initial "Scanning...", 1 header, 1 card with buttons

        header_call = mock_send.call_args_list[1][1]["text"]
        self.assertIn("Found 1 roles at fit 60+", header_call)

        card_call = mock_send.call_args_list[2][1]["text"]
        self.assertIn("Software Engineer - Systems — Cloudflare", card_call)
        self.assertIn("Score: 84/100", card_call)
        self.assertIn("Matched: Python, Go, Docker", card_call)
        self.assertIn("Missing: Rust", card_call)
        self.assertIn("https://boards.greenhouse.io/cloudflare/jobs/999", card_call)

    @patch("app.bot.handlers.answer_telegram_callback", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_callback_skip_updates_db(self, mock_send, mock_ans):
        from app.bot.handlers import handle_telegram_callback
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_callback.db"
            with patch("app.db.DB_PATH", test_db):
                job = JobPosting(
                    id="greenhouse:acme:101",
                    source="greenhouse",
                    company="Acme",
                    role="Junior Developer",
                    location="Remote",
                    url="https://acme.com",
                    jd_text="Requirements: Python.",
                )
                save_job(job)

                cb_query = {
                    "id": "cq_1",
                    "from": {"id": 2111118026},
                    "data": "skip:greenhouse:acme:101",
                    "message": {"chat": {"id": 2111118026}},
                }
                handled, status = await handle_telegram_callback(cb_query)
                self.assertTrue(handled)
                self.assertEqual(status, "skip")
                saved = get_job("greenhouse:acme:101")
                self.assertEqual(saved["status"], "skipped")
                mock_send.assert_called_once()
                self.assertIn("Skipped Junior Developer", mock_send.call_args[1]["text"])

    @patch("app.bot.handlers._process_tailor_jd", new_callable=AsyncMock)
    @patch("app.bot.handlers.answer_telegram_callback", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_callback_apply_approves_and_tailors(self, mock_send, mock_ans, mock_tailor):
        from app.bot.handlers import handle_telegram_callback
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = Path(tmpdir) / "test_apply_cb.db"
            with patch("app.db.DB_PATH", test_db):
                job = JobPosting(
                    id="greenhouse:acme:102",
                    source="greenhouse",
                    company="Acme",
                    role="Software Engineer",
                    location="Remote",
                    url="https://acme.com",
                    jd_text="Job description text with Python and SQL requirements.",
                )
                save_job(job)

                cb_query = {
                    "id": "cq_2",
                    "from": {"id": 2111118026},
                    "data": "apply:greenhouse:acme:102",
                    "message": {"chat": {"id": 2111118026}},
                }
                handled, status = await handle_telegram_callback(cb_query)
                self.assertTrue(handled)
                self.assertEqual(status, "apply (approved)")
                saved = get_job("greenhouse:acme:102")
                self.assertEqual(saved["status"], "approved")
                mock_tailor.assert_called_once_with(chat_id=2111118026, jd_text=job.jd_text)


if __name__ == "__main__":
    unittest.main()
