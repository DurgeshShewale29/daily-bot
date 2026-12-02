"""Tests for resume tailoring, anti-hallucination validation, and PDF rendering."""

import os
import re
import tempfile
import unittest

import support  # noqa: F401  (points the resume loader at the committed example)
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.bot.handlers import handle_telegram_message
from app.db import get_tailored_resumes, save_tailored_resume
from app.resume.render import build_resume_story, render_tailored_pdf
from app.resume.tailor import (
    fill_free_space,
    sort_tech_stack_by_relevance,
    validate_tailored_output,
)


class TestResumeTailoring(unittest.TestCase):
    def setUp(self):
        self.master = {
            "contact": {
                "name": "Jane Doe",
                "email": "jane@example.com",
            },
            "education": [
                {
                    "institution": "National Institute of Technology",
                    "degree": "Bachelor of Technology",
                    "field_of_study": "Computer Science",
                    "start_date": "2021",
                    "end_date": "2025",
                    "gpa": "8.8/10.0",
                }
            ],
            "skills": {
                "languages": ["Python", "SQL"],
                "frameworks": ["FastAPI"],
                "databases": ["PostgreSQL"],
                "tools": ["Docker"],
            },
            "experience": [
                {
                    "company": "TechCorp Solutions",
                    "role": "Intern",
                    "bullets": [
                        "Built 6 REST endpoints serving 1200 daily requests.",
                    ],
                }
            ],
            "projects": [
                {
                    "name": "Task Scheduler",
                    "tech_stack": ["Python", "FastAPI", "Redis", "Docker", "Linux", "Celery", "PostgreSQL", "RabbitMQ"],
                    "bullets": [
                        "Processed 500 tasks per minute.",
                    ],
                },
                {
                    "name": "Analytics Dashboard",
                    "tech_stack": ["React", "Python"],
                    "bullets": ["Visualized query performance metrics."],
                }
            ],
            "certifications": [
                {
                    "name": "AWS Certified Cloud Practitioner",
                    "issuer": "Amazon Web Services",
                    "date": "",  # Empty date
                }
            ],
            "achievements": [
                {
                    "title": "Smart Campus Hack Winner",
                    "description": "",  # Empty description
                    "date": "2023",
                }
            ],
        }

    def test_validation_drops_skill_not_in_master_skills_list(self):
        # Redis is in project tech stack, but not in master['skills'] list
        raw_output = {
            "match_report": {
                "score": 75,
                "matched_skills": ["Python", "Redis", "Golang"],
                "missing_skills": ["Rust"],
                "reasoning": "Good match",
            },
            "tailored_resume": {
                "skills": {
                    "languages": ["Python", "Golang"],
                    "databases": ["Redis"],
                },
                "experience": [],
                "projects": [],
            },
        }

        content, report, warnings = validate_tailored_output(raw_output, self.master)
        # Golang is completely invented
        self.assertNotIn("Golang", content["skills"]["languages"])
        # Redis is in project tech stack, but NOT in master skills list -> must be dropped from skills section
        self.assertNotIn("Redis", content["skills"].get("databases", []))
        self.assertNotIn("Redis", report.matched_skills)
        self.assertIn("Python", content["skills"]["languages"])
        self.assertTrue(any("Golang" in w for w in warnings))
        self.assertTrue(any("Redis" in w for w in warnings))

    def test_validation_drops_invented_employer(self):
        raw_output = {
            "match_report": {"score": 60, "matched_skills": [], "missing_skills": []},
            "tailored_resume": {
                "skills": {},
                "experience": [
                    {
                        "company": "Google",  # Not in master resume!
                        "role": "Engineer",
                        "bullets": ["Did stuff"],
                    }
                ],
                "projects": [],
            },
        }
        content, report, warnings = validate_tailored_output(raw_output, self.master)
        self.assertEqual(len(content["experience"]), 0)
        self.assertTrue(any("Google" in w for w in warnings))

    def test_validation_flags_novel_words_in_bullets(self):
        raw_output = {
            "match_report": {"score": 80, "matched_skills": [], "missing_skills": []},
            "tailored_resume": {
                "skills": {},
                "experience": [
                    {
                        "company": "TechCorp Solutions",
                        "role": "Intern",
                        # 'unprecedented' and 'miraculous' are not in master bullet or JD
                        "bullets": ["Built 6 REST endpoints delivering unprecedented miraculous throughput."],
                    }
                ],
                "projects": [],
            },
        }
        jd_text = "Looking for FastAPI and Python engineer."
        content, report, warnings = validate_tailored_output(raw_output, self.master, jd_text=jd_text)
        self.assertTrue(any("unprecedented" in w for w in warnings))

    def test_project_tech_stack_capped_at_6_and_ranked(self):
        tech_stack = ["Docker", "Linux", "Celery", "FastAPI", "RabbitMQ", "Python", "Redis", "PostgreSQL"]
        jd_text = "Looking for Python, FastAPI, and PostgreSQL developer."
        sorted_stack = sort_tech_stack_by_relevance(tech_stack, jd_text)
        self.assertLessEqual(len(sorted_stack), 6)
        # JD matches (Python, FastAPI, PostgreSQL) must appear first
        self.assertIn("Python", sorted_stack[:3])
        self.assertIn("FastAPI", sorted_stack[:3])
        self.assertIn("PostgreSQL", sorted_stack[:3])

    def test_rendering_skips_empty_fields_cleanly(self):
        # Test certification with no date and achievement with no description
        story = build_resume_story(self.master, scale=1.0)
        cert_ach_text = ""
        for flowable in story:
            if hasattr(flowable, "text"):
                cert_ach_text += " " + flowable.text

        # Must not contain empty parentheses "()" or stray dash without description
        self.assertNotIn("()", cert_ach_text)
        self.assertIn("AWS Certified Cloud Practitioner", cert_ach_text)
        self.assertIn("Amazon Web Services", cert_ach_text)
        self.assertIn("Smart Campus Hack Winner", cert_ach_text)
        # Achievement had no description, so it should not have "Winner — (2023)"
        self.assertNotIn("Winner — (", cert_ach_text)

    def test_education_line_formatting(self):
        story = build_resume_story(self.master, scale=1.0)
        edu_tables = [f for f in story if f.__class__.__name__ == "Table"]
        self.assertTrue(len(edu_tables) >= 1)
        # Check text in table: grade exactly as stored (8.8/10.0), no "GPA:" prepended
        cell_text = edu_tables[0]._cellvalues[0][0].text
        self.assertIn("8.8/10.0", cell_text)
        self.assertNotIn("GPA:", cell_text)

    def test_fill_free_space_adds_missing_internship_and_projects(self):
        # Start with sparse content (0 projects, 0 experience)
        sparse_content = {
            "contact": self.master["contact"],
            "education": self.master["education"],
            "skills": self.master["skills"],
            "experience": [],
            "projects": [],
            "certifications": [],
            "achievements": [],
        }
        filled = fill_free_space(sparse_content, self.master, "Looking for Python developer")
        # Must add all internships from master
        self.assertEqual(len(filled["experience"]), 1)
        self.assertEqual(filled["experience"][0]["company"], "TechCorp Solutions")
        # Must add projects to fill free space
        self.assertTrue(len(filled["projects"]) >= 1)

    def test_pdf_rendering_single_page(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "test.pdf"
            render_tailored_pdf(self.master, out_file)
            self.assertTrue(out_file.exists())
            data = out_file.read_bytes()
            pages = re.findall(rb"/Type\s*/Page\b", data)
            self.assertEqual(len(pages), 1)

    def test_database_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "test.db"
            with patch("app.db.DB_PATH", db_file):
                rec_id = save_tailored_resume(
                    jd_text="sample jd",
                    match_score=85,
                    matched_skills=["Python"],
                    missing_skills=["Go"],
                    reasoning="Good match",
                    pdf_path=str(tmpdir) + "/dummy.pdf",
                    warnings=["dropped item"],
                    company="Acme Corp",
                    role="Dev",
                )
                self.assertGreater(rec_id, 0)
                records = get_tailored_resumes()
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0]["match_score"], 85)

    def test_missing_skill_not_in_jd_dropped(self):
        jd_text = (
            "Looking for a Python and Rust developer. Must know Git and Linux environments. "
            "Experience with FastAPI is a plus."
        )
        raw_output = {
            "match_report": {
                "score": 75,
                "matched_skills": ["Python"],
                "missing_skills": ["Rust", "Kubernetes", "GraphQL"],
                "reasoning": "Candidate knows Python, lacks Rust.",
            },
            "tailored_resume": {
                "skills": {"languages": ["Python"]},
                "experience": [],
                "projects": [],
            },
        }
        content, report, warnings = validate_tailored_output(
            raw_output, self.master, jd_text=jd_text
        )
        # "Rust" is in JD and lacking in candidate -> retained
        self.assertIn("Rust", report.missing_skills)
        # "Kubernetes" and "GraphQL" are NOT in JD -> dropped!
        self.assertNotIn("Kubernetes", report.missing_skills)
        self.assertNotIn("GraphQL", report.missing_skills)
        # Warnings must record dropped missing skills
        self.assertTrue(any("Kubernetes" in w and "missing skill" in w for w in warnings))
        self.assertTrue(any("GraphQL" in w and "missing skill" in w for w in warnings))

    def test_matched_skills_no_false_positives(self):
        from app.resume.tailor import is_skill_explicitly_in_jd
        jd = "Hands-on experience with AI-assisted tools like GitHub Copilot and Python."
        # GitHub Copilot is present, but standalone GitHub is not
        self.assertFalse(is_skill_explicitly_in_jd("GitHub", jd))
        self.assertFalse(is_skill_explicitly_in_jd("Git", jd))
        self.assertFalse(is_skill_explicitly_in_jd("Postman", jd))
        self.assertTrue(is_skill_explicitly_in_jd("Python", jd))

    def test_all_skill_groups_printed_including_ai_and_llm(self):
        from app.resume.tailor import build_ordered_skills_dict
        master = {
            "skills": {
                "languages": ["Python", "Java"],
                "frameworks_and_frontend": ["React", "Angular"],
                "ai_and_llm": ["RAG", "LLM Integration"],
                "tools_and_infrastructure": ["Docker"],
            }
        }
        jd = "Looking for an engineer with React and Angular skills."
        ordered_skills = build_ordered_skills_dict(master, jd)
        # All groups must be present
        self.assertIn("ai_and_llm", ordered_skills)
        self.assertIn("frameworks_and_frontend", ordered_skills)
        self.assertIn("languages", ordered_skills)
        self.assertIn("tools_and_infrastructure", ordered_skills)
        # frameworks_and_frontend has 2 matches, so it must be first
        first_group = list(ordered_skills.keys())[0]
        self.assertEqual(first_group, "frameworks_and_frontend")

    def test_experience_risks_and_score_capping(self):
        from app.resume.tailor import check_experience_and_education_risks
        master = {
            "experience": [
                {"role": "Intern", "company": "A", "start_date": "Jan 2024", "end_date": "Mar 2024"},
                {"role": "Intern", "company": "B", "start_date": "May 2024", "end_date": "July 2024"},
            ],
            "education": [
                {"degree": "Bachelor of Technology", "end_date": "Present", "gpa": "3rd Year"}
            ]
        }
        jd = "Job Title: Full Stack Developer | 1-3 Years Experience. Requires Bachelor's degree."
        risk_line, cap_exp, cap_deg = check_experience_and_education_risks(master, jd)
        self.assertIsNotNone(risk_line)
        self.assertIn("JD asks 1-3 years", risk_line)
        self.assertIn("resume shows about 6 months (A 3, B 3)", risk_line)
        self.assertTrue(cap_exp)
        self.assertTrue(cap_deg)

    def test_project_with_no_bullets_skipped(self):
        raw_output = {
            "match_report": {"score": 80, "matched_skills": [], "missing_skills": []},
            "tailored_resume": {
                "skills": {},
                "experience": [],
                "projects": [
                    {"name": "Task Scheduler", "bullets": []},  # No bullets!
                    {"name": "Analytics Dashboard", "bullets": ["Built a dashboard."]},
                ],
            },
        }
        content, report, warnings = validate_tailored_output(raw_output, self.master)
        proj_names = [p["name"] for p in content["projects"]]
        self.assertNotIn("Task Scheduler", proj_names)
        self.assertIn("Analytics Dashboard", proj_names)

    def test_education_left_aligned(self):
        story = build_resume_story(self.master, scale=1.0)
        edu_tables = [f for f in story if f.__class__.__name__ == "Table"]
        self.assertTrue(len(edu_tables) >= 1)
        self.assertEqual(edu_tables[0].hAlign, "LEFT")


class TestTailorBotCommand(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["ALLOWED_USER_ID"] = "2111118026"
        os.environ["GEMINI_API_KEY"] = "fake_key"
        os.environ["GEMINI_MODEL"] = "gemini-3.5-flash-lite"

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_tailor_prompts_for_jd(self, mock_send):
        message = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "/tailor",
        }
        handled, status = await handle_telegram_message(message)
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (prompted)")
        mock_send.assert_called_once()
        self.assertIn("job description", mock_send.call_args[1]["text"])

    @patch("app.bot.handlers.send_telegram_document", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    @patch("app.bot.handlers.tailor_resume")
    @patch("app.bot.handlers.render_tailored_pdf")
    async def test_tailor_processes_subsequent_jd(
        self, mock_render, mock_tailor, mock_send, mock_doc
    ):
        from app.resume.tailor import MatchReport, TailoredResumeResult

        mock_tailor.return_value = TailoredResumeResult(
            match_report=MatchReport(
                score=90,
                matched_skills=["Python"],
                missing_skills=["Rust"],
                reasoning="Solid match",
            ),
            tailored_content={"contact": {"name": "Jane"}},
            warnings=[],
        )
        mock_render.return_value = Path("data/tailored_resumes/dummy.pdf")

        # Step 1: /tailor
        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor"}
        )

        # Step 2: send valid JD text (>= 40 words and >= 250 characters)
        valid_jd = (
            "We are seeking a talented Junior Python and FastAPI Developer to join our backend engineering team. "
            "In this role, you will build scalable REST APIs, design database schemas with PostgreSQL, write clean "
            "unit tests using pytest, and collaborate with frontend developers building React applications. "
            "Requirements include a B.Tech in Computer Science, solid knowledge of Python data structures, "
            "Git version control, Docker containerization, and RESTful architectural principles."
        )
        jd_msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": valid_jd,
        }
        handled, status = await handle_telegram_message(jd_msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (success)")
        mock_doc.assert_called_once()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_reject_two_word_jd(self, mock_send):
        from app.bot.handlers import _user_states

        # 1. Start /tailor
        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor"}
        )
        mock_send.reset_mock()

        # 2. Send 2-word JD
        short_msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "text": "Python developer",
        }
        handled, status = await handle_telegram_message(short_msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (too short)")
        mock_send.assert_called_once_with(
            chat_id=2111118026,
            text="That looks too short to be a job description. Paste the full JD or upload it as a .txt file.",
        )
        # Verify user state is still waiting for JD
        self.assertIn("2111118026", _user_states)
        self.assertEqual(_user_states["2111118026"]["state"], "waiting_for_jd")

    @patch("app.bot.handlers.send_telegram_document", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    @patch("app.bot.handlers.tailor_resume")
    @patch("app.bot.handlers.render_tailored_pdf")
    async def test_jd_exactly_at_limit(
        self, mock_render, mock_tailor, mock_send, mock_doc
    ):
        from app.bot.handlers import is_valid_jd_length
        from app.resume.tailor import MatchReport, TailoredResumeResult

        mock_tailor.return_value = TailoredResumeResult(
            match_report=MatchReport(
                score=80,
                matched_skills=["Python"],
                missing_skills=[],
                reasoning="Matched",
            ),
            tailored_content={"contact": {"name": "Jane"}},
            warnings=[],
        )
        mock_render.return_value = Path("data/tailored_resumes/dummy.pdf")

        # Construct text with exactly 40 words and exactly 250 characters
        # 39 words of 5 letters + 39 spaces = 234 characters; 1 word of 16 characters = 250 total characters
        words = ["alpha"] * 39 + ["sixteencharacter"]
        exact_limit_jd = " ".join(words)
        self.assertEqual(len(exact_limit_jd.split()), 40)
        self.assertEqual(len(exact_limit_jd), 250)
        self.assertTrue(is_valid_jd_length(exact_limit_jd))

        # Check that 1 character below limit fails
        under_char = exact_limit_jd[:-1]
        self.assertEqual(len(under_char), 249)
        self.assertFalse(is_valid_jd_length(under_char))

        # Check that 1 word below limit fails
        under_word = " ".join(words[:39]) + "a" * 50
        self.assertEqual(len(under_word.split()), 39)
        self.assertFalse(is_valid_jd_length(under_word))

        # Start /tailor and submit a valid limit JD
        valid_limit_jd = (
            "Job Title: Python Developer\n"
            "We are seeking a candidate with 1-2 years experience. "
            "Key responsibilities include designing RESTful APIs, building scalable backend services, "
            "and writing automated tests. Required qualifications: B.Tech degree in Computer Science, "
            "proficiency in Python, React, and Git."
        )
        self.assertTrue(is_valid_jd_length(valid_limit_jd))

        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor"}
        )
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": valid_limit_jd}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (success)")
        mock_doc.assert_called_once()

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_tailor_then_ping_then_plain_text(self, mock_send):
        from app.bot.handlers import _user_states

        # 1. Send /tailor
        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor"}
        )
        self.assertIn("2111118026", _user_states)

        # 2. Send /ping -> must reply pong and clear waiting state
        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/ping"}
        )
        self.assertNotIn("2111118026", _user_states)
        mock_send.assert_called_with(chat_id=2111118026, text="pong")
        mock_send.reset_mock()

        # 3. Send plain text job description -> rejected because no /tailor is pending
        long_plain_jd = (
            "We are seeking a talented Junior Python and FastAPI Developer to join our backend engineering team. "
            "In this role, you will build scalable REST APIs, design database schemas with PostgreSQL, write clean "
            "unit tests using pytest, and collaborate with frontend developers building React applications."
        )
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": long_plain_jd}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "unprompted_jd")
        mock_send.assert_called_once_with(
            chat_id=2111118026,
            text="Send /tailor first, then the job description.",
        )

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_file_with_no_pending_tailor(self, mock_send):
        from app.bot.handlers import _user_states
        _user_states.pop("2111118026", None)

        file_msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "document": {
                "file_name": "job_description.txt",
                "file_id": "file_abc_123",
            },
        }
        handled, status = await handle_telegram_message(file_msg)
        self.assertTrue(handled)
        self.assertEqual(status, "unprompted_file")
        mock_send.assert_called_once_with(
            chat_id=2111118026,
            text="Send /tailor first, then the job description.",
        )

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_cancel_command_clears_state(self, mock_send):
        from app.bot.handlers import _user_states

        # Initiate /tailor
        await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor"}
        )
        self.assertIn("2111118026", _user_states)
        mock_send.reset_mock()

        # Send /cancel
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/cancel"}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/cancel")
        self.assertNotIn("2111118026", _user_states)
        mock_send.assert_called_once_with(chat_id=2111118026, text="Cancelled.")

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_state_expires_after_ten_minutes(self, mock_send):
        import time
        from app.bot.handlers import _user_states

        # Set an expired waiting state (11 minutes ago)
        _user_states["2111118026"] = {
            "state": "waiting_for_jd",
            "timestamp": time.time() - 660,
        }

        long_jd = (
            "We are seeking a talented Junior Python and FastAPI Developer to join our backend engineering team. "
            "In this role, you will build scalable REST APIs, design database schemas with PostgreSQL, write clean "
            "unit tests using pytest, and collaborate with frontend developers building React applications."
        )
        # Message arrives when state is expired
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": long_jd}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "unprompted_jd")
        mock_send.assert_called_once_with(
            chat_id=2111118026,
            text="Send /tailor first, then the job description.",
        )

    @patch("app.bot.handlers.send_telegram_document", new_callable=AsyncMock)
    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    @patch("app.bot.handlers.tailor_resume")
    @patch("app.bot.handlers.render_tailored_pdf")
    async def test_inline_tailor_handling(
        self, mock_render, mock_tailor, mock_send, mock_doc
    ):
        from app.bot.handlers import _user_states
        from app.resume.tailor import MatchReport, TailoredResumeResult

        mock_tailor.return_value = TailoredResumeResult(
            match_report=MatchReport(
                score=88,
                matched_skills=["Python"],
                missing_skills=[],
                reasoning="Match",
            ),
            tailored_content={"contact": {"name": "Jane"}},
            warnings=[],
        )
        mock_render.return_value = Path("data/tailored_resumes/dummy.pdf")

        # 1. Inline /tailor with short text -> ignored as too short, asks for JD
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": "/tailor developer"}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (prompted)")
        self.assertIn("2111118026", _user_states)

        # 2. Inline /tailor with long enough JD -> immediately processed
        valid_jd = (
            "We are seeking a talented Junior Python and FastAPI Developer to join our backend engineering team. "
            "In this role, you will build scalable REST APIs, design database schemas with PostgreSQL, write clean "
            "unit tests using pytest, and collaborate with frontend developers building React applications. "
            "Requirements include a B.Tech in Computer Science, solid knowledge of Python data structures, "
            "Git version control, Docker containerization, and RESTful architectural principles."
        )
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": f"/tailor {valid_jd}"}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (success)")
        mock_doc.assert_called_once()


class TestJDValidityAndInCodeScoring(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["TELEGRAM_BOT_TOKEN"] = "test_bot_token"
        os.environ["ALLOWED_USER_ID"] = "2111118026"
        from app.resume.tailor import load_master_resume
        self.master = load_master_resume()

    def test_start_message_rejected_by_validate_jd_text(self):
        from app.bot.handlers import START_MESSAGE
        from app.resume.tailor import INVALID_JD_REFUSAL_MESSAGE, validate_jd_text

        is_valid, msg, signals, skills = validate_jd_text(START_MESSAGE, master=self.master)
        self.assertFalse(is_valid)
        self.assertEqual(msg, INVALID_JD_REFUSAL_MESSAGE)

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_start_message_rejected_in_bot_flow(self, mock_send):
        from app.bot.handlers import START_MESSAGE, _user_states, handle_telegram_message
        from app.resume.tailor import INVALID_JD_REFUSAL_MESSAGE

        _user_states["2111118026"] = {"state": "waiting_for_jd", "timestamp": 9999999999.0}
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": START_MESSAGE}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (not a jd)")
        mock_send.assert_called_once_with(chat_id=2111118026, text=INVALID_JD_REFUSAL_MESSAGE)
        # Keeps waiting for a JD
        self.assertIn("2111118026", _user_states)
        self.assertEqual(_user_states["2111118026"]["state"], "waiting_for_jd")

    def test_sixty_word_recipe_rejected_by_validate_jd_text(self):
        from app.resume.tailor import INVALID_JD_REFUSAL_MESSAGE, validate_jd_text

        recipe = (
            "To make delicious chocolate chip cookies, preheat your oven to 375 degrees Fahrenheit. "
            "In a large bowl, cream together softened butter, white sugar, and brown sugar until smooth. "
            "Beat in eggs one at a time, then stir in vanilla extract. Dissolve baking soda in hot water "
            "and add to mixture with salt. Stir in flour, chocolate chips, and chopped walnuts. "
            "Drop large spoonfuls onto ungreased baking sheets and bake for about 10 minutes until golden."
        )
        word_count = len(recipe.split())
        self.assertGreaterEqual(word_count, 60)

        is_valid, msg, signals, skills = validate_jd_text(recipe, master=self.master)
        self.assertFalse(is_valid)
        self.assertEqual(msg, INVALID_JD_REFUSAL_MESSAGE)

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_recipe_rejected_in_bot_flow(self, mock_send):
        from app.bot.handlers import _user_states, handle_telegram_message
        from app.resume.tailor import INVALID_JD_REFUSAL_MESSAGE

        recipe = (
            "To make delicious chocolate chip cookies, preheat your oven to 375 degrees Fahrenheit. "
            "In a large bowl, cream together softened butter, white sugar, and brown sugar until smooth. "
            "Beat in eggs one at a time, then stir in vanilla extract. Dissolve baking soda in hot water "
            "and add to mixture with salt. Stir in flour, chocolate chips, and chopped walnuts. "
            "Drop large spoonfuls onto ungreased baking sheets and bake for about 10 minutes until golden."
        )
        _user_states["2111118026"] = {"state": "waiting_for_jd", "timestamp": 9999999999.0}
        handled, status = await handle_telegram_message(
            {"from": {"id": 2111118026}, "chat": {"id": 2111118026}, "text": recipe}
        )
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (not a jd)")
        mock_send.assert_called_once_with(chat_id=2111118026, text=INVALID_JD_REFUSAL_MESSAGE)
        self.assertIn("2111118026", _user_states)

    def test_sample_jd_passes_validation(self):
        from app.resume.tailor import validate_jd_text
        sample_jd_path = Path("data/sample_jd.txt")
        self.assertTrue(sample_jd_path.is_file())
        sample_jd = sample_jd_path.read_text(encoding="utf-8")

        is_valid, msg, signals, skills = validate_jd_text(sample_jd, master=self.master)
        self.assertTrue(is_valid)
        self.assertGreaterEqual(len(signals), 3)
        self.assertGreaterEqual(len(skills), 2)

    @patch("app.resume.tailor.generate")
    def test_sample_jd_end_to_end_tailoring(self, mock_gen):
        import json
        from app.resume.tailor import tailor_resume
        sample_jd = Path("data/sample_jd.txt").read_text(encoding="utf-8")

        mock_gen.return_value = json.dumps({
            "role_title": "Graduate Software Engineer",
            "required_skills": ["Python", "FastAPI", "React", "SQL", "Git"],
            "preferred_skills": ["AWS", "Kafka", "Docker"],
            "years_of_experience": "0-1 years",
            "degree_required": "B.Tech or B.E. in Computer Science",
            "tailored_resume": {
                "experience": [],
                "projects": []
            }
        })

        result = tailor_resume(sample_jd)
        report = result.match_report
        self.assertGreater(report.score, 0)
        self.assertIn("Python", report.matched_skills)
        self.assertIn("React", report.matched_skills)
        self.assertTrue("Matched" in report.reasoning)
        self.assertNotIn("AI", report.reasoning.split(".")[0])

    def test_jd_asking_three_years_experience_score_capped_at_75(self):
        from app.resume.tailor import compute_match_report_in_code

        jd_text = (
            "Job Title: Senior Software Engineer\n"
            "Requirements: Requires 3 years of experience in Python and full-stack development.\n"
            "Responsibilities: Build scalable systems and lead architecture.\n"
            "Qualifications: Bachelor of Engineering required.\n"
            "Required Skills: Python, Java, React, Node.js.\n"
            "Preferred Skills: Docker."
        )
        # Python, React and Node.js are in the example resume; Java is not.
        # Uncapped: earned = 2*3 + 1 (Docker) = 7, total = 2*4 + 1 = 9 -> 78%.
        # The experience cap (3 years asked, about 3 months shown) lowers it to 75.
        report, warnings = compute_match_report_in_code(
            extracted_required=["Python", "Java", "React", "Node.js"],
            extracted_preferred=["Docker"],
            master=self.master,
            jd_text=jd_text,
        )
        self.assertEqual(report.score, 75)
        self.assertIsNotNone(report.risks)
        self.assertIn("JD asks 3 years", report.risks)
        self.assertIn("resume shows about 3 months (TechCorp Solutions 3)", report.risks)
        self.assertIn("Score capped at 75", report.reasoning)

    def test_llm_response_lists_skill_not_in_jd_dropped(self):
        from app.resume.tailor import compute_match_report_in_code

        jd_text = (
            "Role: Backend Engineer\n"
            "Requirements: 1 year experience in software engineering.\n"
            "Responsibilities: Develop microservices.\n"
            "Required Skills: Python, Java.\n"
            "Preferred Skills: Git."
        )
        # LLM hallucinates skills that are NOT anywhere in the JD text: 'GraphQL', 'Ruby', 'Kubernetes'
        extracted_required = ["Python", "Java", "GraphQL", "Ruby"]
        extracted_preferred = ["Git", "Kubernetes"]

        report, warnings = compute_match_report_in_code(
            extracted_required=extracted_required,
            extracted_preferred=extracted_preferred,
            master=self.master,
            jd_text=jd_text,
        )

        self.assertNotIn("GraphQL", report.matched_skills)
        self.assertNotIn("GraphQL", report.missing_skills)
        self.assertNotIn("Ruby", report.matched_skills)
        self.assertNotIn("Ruby", report.missing_skills)
        self.assertNotIn("Kubernetes", report.matched_skills)
        self.assertNotIn("Kubernetes", report.missing_skills)

        self.assertTrue(any("Dropped extracted skill not in JD: 'GraphQL'" in w for w in warnings))
        self.assertTrue(any("Dropped extracted skill not in JD: 'Ruby'" in w for w in warnings))
        self.assertTrue(any("Dropped extracted skill not in JD: 'Kubernetes'" in w for w in warnings))

    def test_few_skills_named_low_confidence_reasoning(self):
        from app.resume.tailor import compute_match_report_in_code

        jd_text = (
            "Role: Python Programmer\n"
            "Requirements: Experience with Python development.\n"
            "Responsibilities: Write scripts.\n"
            "Required Skills: Python."
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["Python"],
            extracted_preferred=[],
            master=self.master,
            jd_text=jd_text,
        )
        self.assertEqual(report.reasoning, "Few skills named in this JD, score is low confidence.")

    def test_weighted_scoring_calculation(self):
        from app.resume.tailor import compute_match_report_in_code

        jd_text = (
            "Role: Software Developer\n"
            "Requirements: 0-1 years experience.\n"
            "Responsibilities: Full stack features.\n"
            "Required Skills: Python, Java.\n"
            "Preferred Skills: Docker, AWS."
        )
        # Required: Python (matched), Java (missing) -> 2 earned, 4 total weight
        # Preferred: Docker (matched), AWS (missing) -> 1 earned, 1 total weight
        # Total earned: 3, total weight: 6 -> 3/6 = 50%
        report, warnings = compute_match_report_in_code(
            extracted_required=["Python", "Java"],
            extracted_preferred=["Docker", "AWS"],
            master=self.master,
            jd_text=jd_text,
        )
        self.assertEqual(report.score, 50)
        self.assertEqual(sorted(report.matched_skills), ["Docker", "Python"])
        self.assertEqual(sorted(report.missing_skills), ["AWS", "Java"])

    def test_subsumption_matching_sql_nosql_rest(self):
        """Test: JD with 'SQL, NoSQL, REST APIs' and a master with MySQL, MongoDB (matched)."""
        from app.resume.skills_config import get_candidate_skill_evidence
        from app.resume.tailor import compute_match_report_in_code

        custom_master = {
            "skills": {
                "languages": ["MySQL"],
                "databases": ["MongoDB"],
                "tools": ["REST APIs"],
            },
            "experience": [],
            "projects": [],
            "education": [{"degree": "B.Tech", "end_date": "2024", "gpa": "8.0"}],
        }
        jd_text = (
            "Job Title: Backend Developer\n"
            "Requirements: Strong knowledge of SQL, NoSQL, and REST APIs.\n"
            "Responsibilities: Design APIs and database models.\n"
            "Required Skills: SQL, NoSQL, REST APIs."
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["SQL", "NoSQL", "REST APIs"],
            extracted_preferred=[],
            master=custom_master,
            jd_text=jd_text,
        )
        self.assertEqual(report.missing_skills, [])
        self.assertIn("SQL", report.matched_skills)
        self.assertIn("NoSQL", report.matched_skills)
        self.assertIn("REST APIs", report.matched_skills)
        self.assertEqual(report.score, 100)

        # Test truthful direction: generic SQL in resume does NOT count as MySQL in JD
        sql_only_master = {
            "skills": {"languages": ["SQL"]},
            "experience": [],
            "projects": [],
            "education": [],
        }
        matched_mysql, _ = get_candidate_skill_evidence("MySQL", sql_only_master)
        self.assertFalse(matched_mysql)

    def test_duplicate_concept_in_jd_counted_once(self):
        """Test: 'APIs' and 'REST APIs' in one JD (counted once)."""
        from app.resume.tailor import compute_match_report_in_code

        custom_master = {
            "skills": {
                "tools": ["REST APIs"],
            },
            "experience": [],
            "projects": [],
            "education": [{"degree": "B.Tech", "end_date": "2024", "gpa": "8.0"}],
        }
        jd_text = (
            "Job Title: API Engineer\n"
            "Requirements: Experience with APIs and REST APIs.\n"
            "Responsibilities: Build scalable backend endpoints.\n"
            "Required Skills: APIs, REST APIs."
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["APIs", "REST APIs"],
            extracted_preferred=[],
            master=custom_master,
            jd_text=jd_text,
        )
        self.assertEqual(len(report.matched_skills), 1)
        self.assertEqual(report.matched_skills[0], "REST APIs")
        self.assertEqual(report.missing_skills, [])
        self.assertEqual(report.score, 100)

    def test_spring_boot_present_only_in_project_tech_stack_marked_project(self):
        """Test: 'Spring Boot' present only in a project tech_stack (matched, marked project)."""
        from app.resume.tailor import compute_match_report_in_code

        custom_master = {
            "skills": {
                "languages": ["Java"],
            },
            "experience": [],
            "projects": [
                {
                    "name": "Microservices Project",
                    "tech_stack": ["Java", "Spring Boot"],
                    "bullets": ["Developed services using Spring Boot."],
                }
            ],
            "education": [{"degree": "B.Tech", "end_date": "2024", "gpa": "8.0"}],
        }
        jd_text = (
            "Job Title: Java Backend Developer\n"
            "Requirements: Knowledge of Java and Spring Boot.\n"
            "Responsibilities: Develop microservices.\n"
            "Required Skills: Java, Spring Boot."
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["Java", "Spring Boot"],
            extracted_preferred=[],
            master=custom_master,
            jd_text=jd_text,
        )
        self.assertIn("Java", report.matched_skills)
        self.assertIn("Spring Boot (used in projects)", report.matched_skills)
        self.assertNotIn("Spring Boot", report.missing_skills)

    def test_cap_message_hidden_when_score_is_below_cap(self):
        """Test: cap message hidden when score is below the cap."""
        from app.resume.tailor import compute_match_report_in_code

        custom_master = {
            "skills": {
                "languages": ["Python"],
            },
            "experience": [
                {"role": "Intern", "company": "Alpha", "start_date": "Jan 2024", "end_date": "Feb 2024"},
            ],
            "projects": [],
            "education": [{"degree": "B.Tech", "end_date": "2024", "gpa": "8.0"}],
        }
        # JD asks 3 years -> triggers cap_exp (cap at 75).
        # Candidate has only 1 of 4 required skills -> score = 25%.
        jd_text = (
            "Job Title: Senior Software Engineer\n"
            "Requirements: Requires 3 years of experience.\n"
            "Responsibilities: Lead architecture.\n"
            "Required Skills: Python, Golang, Rust, Kubernetes."
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["Python", "Golang", "Rust", "Kubernetes"],
            extracted_preferred=[],
            master=custom_master,
            jd_text=jd_text,
        )
        self.assertEqual(report.score, 25)
        self.assertIsNotNone(report.risks)
        self.assertIn("JD asks 3 years", report.risks)
        self.assertNotIn("capped at", report.reasoning.lower())

    def test_vue_in_bullet_not_matched_as_candidate_skill(self):
        """Test Prompt A: Vue mentioned only in bullet text is NOT matched as candidate skill."""
        from app.resume.skills_config import get_candidate_skill_evidence
        custom_master = {
            "skills": {
                "languages": ["Python", "JavaScript"],
                "frameworks": ["React"],
            },
            "projects": [
                {
                    "name": "Spark AI",
                    "tech_stack": ["React", "TypeScript"],
                    "bullets": [
                        "Developed an in-browser IDE that autonomously previews multi-file applications (React, Next.js, Vue)."
                    ],
                }
            ],
        }
        is_matched, ev_type = get_candidate_skill_evidence("Vue", custom_master)
        self.assertFalse(is_matched)
        self.assertEqual(ev_type, "")

    def test_degree_regex_does_not_fire_on_english_word_be(self):
        """Test Prompt A: The English verb 'be' does not trigger degree cap."""
        from app.resume.tailor import check_experience_and_education_risks
        custom_master = {
            "education": [{"degree": "Bachelor of Engineering", "end_date": "Present", "gpa": "3rd Year"}],
            "experience": [{"role": "Intern", "company": "TechCorp", "start_date": "May 2024", "end_date": "July 2024"}],
        }
        jd_text = (
            "Job Title: Python Developer\n"
            "You will be working with a great team. You must be able to communicate effectively. "
            "Responsibilities include writing clean code and being proactive."
        )
        risks, cap_exp, cap_deg = check_experience_and_education_risks(custom_master, jd_text)
        self.assertFalse(cap_deg)

    def test_experience_regex_ignores_company_years(self):
        """Test Prompt A: Company history like 'for 25 years' does not cap candidate experience."""
        from app.resume.tailor import check_experience_and_education_risks
        custom_master = {
            "education": [{"degree": "Bachelor", "end_date": "2024", "gpa": "8.0"}],
            "experience": [{"role": "Intern", "company": "TechCorp", "start_date": "Jan 2024", "end_date": "Jun 2024"}],
        }
        jd_text = (
            "About us: For over 25 years, our company has built enterprise applications. "
            "We are seeking a junior developer with 0-1 years experience."
        )
        risks, cap_exp, cap_deg = check_experience_and_education_risks(custom_master, jd_text)
        self.assertFalse(cap_exp)
        if risks:
            self.assertNotIn("25 years", risks)

    def test_unparseable_dates_do_not_fabricate_two_months(self):
        """Test Prompt A: Missing dates do not invent phantom '2 months'."""
        from app.resume.tailor import check_experience_and_education_risks
        custom_master = {
            "education": [],
            "experience": [{"role": "Intern", "company": "MysteryCorp", "start_date": "", "end_date": ""}],
        }
        jd_text = "Looking for developer with 1 year experience."
        risks, cap_exp, cap_deg = check_experience_and_education_risks(custom_master, jd_text)
        self.assertIsNotNone(risks)
        self.assertNotIn("about 2 months", risks)
        self.assertIn("duration unstated", risks)

    def test_preferred_classification_does_not_leak_across_sections(self):
        """Test Prompt A: Skills in Requirements section are not marked preferred just because Preferred appears earlier."""
        from app.resume.tailor import compute_match_report_in_code
        custom_master = {
            "skills": {"languages": ["Python", "Rust"], "frameworks": ["Django"]},
            "projects": [],
            "education": [],
        }
        jd_text = (
            "Job Title: Software Engineer\n\n"
            "Preferred Qualifications:\n"
            "- Experience with Docker and AWS is preferred.\n\n"
            "Requirements:\n"
            "- Solid proficiency in Python and Rust is required.\n"
        )
        report, warnings = compute_match_report_in_code(
            extracted_required=["Python", "Rust"],
            extracted_preferred=["Docker", "AWS"],
            master=custom_master,
            jd_text=jd_text,
        )
        self.assertIn("Python", report.matched_skills)
        self.assertIn("Rust", report.matched_skills)
        self.assertIn("2 of 2 required", report.reasoning)

    def test_ai_assisted_coding_tools_not_mapped_to_copilot(self):
        """Test Prompt A: AI-assisted coding tools does not force-map to GitHub Copilot."""
        from app.resume.skills_config import resolve_canonical_concept
        concept = resolve_canonical_concept("ai assisted coding tools")
        self.assertNotEqual(concept, "GitHub Copilot")

    def test_sanitize_master_for_llm_strips_pii(self):
        """Test Prompt B: Master resume email, phone, and links are removed before sending to LLM."""
        from app.resume.tailor import sanitize_master_for_llm
        master = {
            "contact": {
                "name": "Durgesh Shewale",
                "email": "private@example.com",
                "phone": "+91 9999999999",
                "location": "Nashik",
                "linkedin": "https://linkedin.com/in/secret",
            },
            "education": [],
        }
        sanitized = sanitize_master_for_llm(master)
        self.assertNotIn("email", sanitized["contact"])
        self.assertNotIn("phone", sanitized["contact"])
        self.assertNotIn("linkedin", sanitized["contact"])
        self.assertEqual(sanitized["contact"]["name"], "Durgesh Shewale")

    def test_redact_secrets_cleans_token_and_keys(self):
        """Test Prompt B: redact_secrets scrubs bot tokens and API keys."""
        from app.bot.handlers import redact_secrets
        os.environ["TELEGRAM_BOT_TOKEN"] = "token_abc_12345"
        os.environ["GEMINI_API_KEY"] = "gemini_key_67890"
        os.environ["GROQ_API_KEY"] = "groq_key_99999"
        raw_error = "Error connecting to https://api.telegram.org/bottoken_abc_12345/send with groq_key_99999"
        cleaned = redact_secrets(raw_error)
        self.assertNotIn("token_abc_12345", cleaned)
        self.assertNotIn("groq_key_99999", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_tailor_rejects_non_txt_file(self, mock_send):
        """Test Prompt B: Non-.txt file upload is rejected."""
        from app.bot.handlers import _user_states, handle_telegram_message
        _user_states["2111118026"] = {"state": "waiting_for_jd", "timestamp": 9999999999.0}
        file_msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "document": {
                "file_name": "resume.pdf",
                "file_id": "file_pdf_123",
                "file_size": 2048,
            },
        }
        handled, status = await handle_telegram_message(file_msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (invalid file type)")
        mock_send.assert_called_once()
        self.assertIn("plain .txt file", mock_send.call_args[1]["text"])

    @patch("app.bot.handlers.send_telegram_message", new_callable=AsyncMock)
    async def test_tailor_rejects_large_file(self, mock_send):
        """Test Prompt B: File > 100 KB is rejected."""
        from app.bot.handlers import _user_states, handle_telegram_message
        _user_states["2111118026"] = {"state": "waiting_for_jd", "timestamp": 9999999999.0}
        file_msg = {
            "from": {"id": 2111118026},
            "chat": {"id": 2111118026},
            "document": {
                "file_name": "huge_jd.txt",
                "file_id": "file_txt_123",
                "file_size": 150_000,
            },
        }
        handled, status = await handle_telegram_message(file_msg)
        self.assertTrue(handled)
        self.assertEqual(status, "/tailor (file too large)")
        mock_send.assert_called_once()
        self.assertIn("under 100 KB", mock_send.call_args[1]["text"])


if __name__ == "__main__":
    unittest.main()

