"""Tests for job fit scoring, company interleaving, and the empty-result message."""

import json
import unittest

from app.bot.handlers import _format_empty_result
from app.jobs.fetcher import DiscoveryStats, _interleave_by_company
from app.jobs.fit import LOW_SIGNAL_CAP, MIN_FIT_SCORE, score_job_fit
from app.jobs.models import JobPosting
from app.resume.tailor import EXAMPLE_RESUME_PATH, validate_jd_text

STRONG_JD = (
    "Job Title: Software Engineer\n"
    "Requirements: Python, FastAPI, PostgreSQL, Docker, Git, REST APIs.\n"
    "Responsibilities: Build backend services and REST APIs. "
    "Experience with Redis is a plus. 0-1 years experience."
)
TWO_SKILL_JD = (
    "Job Title: Software Engineer\n"
    "Requirements: Python and PostgreSQL. Responsibilities: Build services. "
    "Experience with teams."
)
SENIOR_JD = (
    "Job Title: Software Engineer\n"
    "Requirements: 5+ years of experience. Python, FastAPI, PostgreSQL, Docker, Git. "
    "Responsibilities: lead services."
)


def _example_master() -> dict:
    with open(EXAMPLE_RESUME_PATH, encoding="utf-8") as f:
        return json.load(f)


def _score(jd: str):
    master = _example_master()
    is_valid, _, _, skills = validate_jd_text(jd, master=master)
    assert is_valid, "test JD must pass JD validation"
    return score_job_fit(jd, skills, master)


class TestJobFit(unittest.TestCase):
    def test_strong_match_qualifies(self):
        fit = _score(STRONG_JD)
        self.assertGreaterEqual(fit.score, MIN_FIT_SCORE)
        self.assertTrue(fit.qualifies)
        self.assertEqual(fit.caps_applied, [])

    def test_two_recognised_skills_cannot_score_full_marks(self):
        # Before this change, a JD naming two skills the resume has scored 100.
        fit = _score(TWO_SKILL_JD)
        self.assertLessEqual(fit.score, LOW_SIGNAL_CAP)
        self.assertFalse(fit.qualifies)
        self.assertTrue(any("only 2 recognised skills" in c for c in fit.caps_applied))

    def test_experience_requirement_beyond_resume_is_capped(self):
        fit = _score(SENIOR_JD)
        self.assertFalse(fit.qualifies)
        self.assertTrue(any("experience requirement" in c for c in fit.caps_applied))
        self.assertIn("5+ years", fit.risks or "")

    def test_reasoning_explains_the_cap(self):
        fit = _score(TWO_SKILL_JD)
        self.assertIn("Score capped at", fit.reasoning)


class TestInterleaveByCompany(unittest.TestCase):
    def _job(self, company: str, n: int) -> JobPosting:
        return JobPosting(
            id=f"{company}:{n}", source="greenhouse", company=company,
            role="Software Engineer", location="Remote", url="", jd_text="x",
        )

    def test_round_robin_keeps_order_within_company(self):
        jobs = [self._job("A", 1), self._job("A", 2), self._job("A", 3), self._job("B", 1), self._job("C", 1)]
        ids = [j.id for j in _interleave_by_company(jobs)]
        self.assertEqual(ids, ["A:1", "B:1", "C:1", "A:2", "A:3"])

    def test_one_large_board_does_not_fill_the_window(self):
        big = [self._job("Big", n) for n in range(100)]
        small = [self._job("Small", 1)]
        first_ten = [j.company for j in _interleave_by_company(big + small)[:10]]
        self.assertIn("Small", first_ten)


class TestEmptyResultMessage(unittest.TestCase):
    def test_no_candidates(self):
        text = _format_empty_result(DiscoveryStats(fetched=5000, candidates=0))
        self.assertIn("none were new engineering roles", text)

    def test_candidates_but_none_scoreable(self):
        text = _format_empty_result(DiscoveryStats(fetched=5000, candidates=40, scored=0))
        self.assertIn("none had enough recognisable skills", text)

    def test_scored_but_below_bar_states_best_score(self):
        text = _format_empty_result(
            DiscoveryStats(fetched=5000, candidates=40, scored=40, qualifying=0, best_score=58)
        )
        self.assertIn(f"fit bar of {MIN_FIT_SCORE}/100", text)
        self.assertIn("best was 58/100", text)
        self.assertIn("not an error", text)


if __name__ == "__main__":
    unittest.main()
