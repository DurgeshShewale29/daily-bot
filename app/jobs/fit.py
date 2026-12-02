"""Fit scoring for discovered jobs.

The resume tailor's score answers "how much of this JD do I cover?". That is the
wrong question for choosing jobs: a JD that names two skills you have scores 100.
This module adds the checks a job list needs, and reports every cap it applied.
"""

from dataclasses import dataclass, field
from typing import Any

from app.resume.tailor import (
    check_experience_and_education_risks,
    compute_match_report_in_code,
)

# A job must reach this fit score to be shown. Below it, the job is counted and dropped.
MIN_FIT_SCORE = 60
# A score is only trusted when the JD names enough skills we can recognise.
MIN_RECOGNISED_SKILLS = 4
MIN_MATCHED_SKILLS = 3
# Scores for thin signals and for jobs asking for more experience than the resume shows.
LOW_SIGNAL_CAP = 55
EXPERIENCE_CAP = 50


@dataclass
class FitResult:
    """Score and explanation for one job against the master resume."""

    score: int
    matched_skills: list[str]
    missing_skills: list[str]
    reasoning: str
    risks: str | None
    caps_applied: list[str] = field(default_factory=list)

    @property
    def qualifies(self) -> bool:
        return self.score >= MIN_FIT_SCORE


def score_job_fit(
    jd_text: str,
    skills: list[str],
    master: dict[str, Any],
) -> FitResult:
    """Score a job for fit. `skills` are the JD skills already found by validate_jd_text."""
    report = compute_match_report_in_code(
        extracted_required=skills,
        extracted_preferred=[],
        master=master,
        jd_text=jd_text,
    )[0]

    score = report.score
    caps: list[str] = []
    recognised = len(report.matched_skills) + len(report.missing_skills)
    matched = len(report.matched_skills)

    # A thin signal cannot produce a confident score.
    if recognised < MIN_RECOGNISED_SKILLS or matched < MIN_MATCHED_SKILLS:
        if score > LOW_SIGNAL_CAP:
            score = LOW_SIGNAL_CAP
            caps.append(
                f"only {recognised} recognised skills in JD, {matched} matched "
                f"(need {MIN_RECOGNISED_SKILLS} and {MIN_MATCHED_SKILLS})"
            )

    # Experience the JD asks for beyond what the master resume shows.
    risk_line, cap_exp, _cap_deg = check_experience_and_education_risks(master, jd_text)
    if risk_line and cap_exp and score > EXPERIENCE_CAP:
        score = EXPERIENCE_CAP
        caps.append(f"experience requirement ({risk_line})")

    reasoning = report.reasoning
    if caps:
        reasoning = f"{reasoning} Score capped at {score}: {'; '.join(caps)}."

    return FitResult(
        score=score,
        matched_skills=report.matched_skills,
        missing_skills=report.missing_skills,
        reasoning=reasoning,
        risks=risk_line,
        caps_applied=caps,
    )
