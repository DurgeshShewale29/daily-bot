"""Daily career digest generator: openings, skill gaps, and learning nudges."""

import logging
from collections import Counter
from typing import Any

from app.db import get_recent_jobs
from app.llm import generate
from app.resume.tailor import load_master_resume

logger = logging.getLogger(__name__)


def generate_daily_digest(master_resume_path: Any = None) -> str:
    """Generate concise, factual daily career digest.

    Adheres strictly to AGENTS.md writing rules:
    - Concrete facts and real numbers only.
    - No filler phrases, no cheerleading, no exclamation marks.
    - Clear attribution and sources.
    """
    master = load_master_resume(master_resume_path)
    recent_jobs = get_recent_jobs(limit=5, min_score=0)

    # 1. Section: Top Openings
    openings_lines: list[str] = []
    all_missing_skills: list[str] = []

    for idx, j in enumerate(recent_jobs[:3], start=1):
        score_val = j.get("match_score", 0)
        company = j.get("company", "")
        role = j.get("role", "")
        location = j.get("location") or "location not listed"
        url = j.get("url", "")
        missing = j.get("missing_skills", [])
        all_missing_skills.extend(missing)

        missing_text = f" (gaps: {', '.join(missing[:2])})" if missing else ""
        openings_lines.append(
            f"{idx}. {role} — {company} [{location}]\n"
            f"   Match: {score_val}/100{missing_text}\n"
            f"   Link: {url}"
        )

    if not openings_lines:
        openings_section = "No new openings screened today. Run /jobs to refresh."
    else:
        openings_section = "\n\n".join(openings_lines)

    # 2. Section: Skill Gap Insights
    skill_counts = Counter(all_missing_skills)
    top_missing = [skill for skill, count in skill_counts.most_common(3)]
    if top_missing:
        skills_section = f"Common gaps in recent job postings: {', '.join(top_missing)}."
    else:
        skills_section = "No critical skill gaps identified across recent screened roles."

    # 3. Section: Technical Learning Nudge
    target_skill = top_missing[0] if top_missing else "System Design"
    prompt = (
        f"Write a 2-sentence technical learning prompt for a computer engineering student on the topic: '{target_skill}'. "
        "Strict rules: Be direct and technical. Zero filler. No 'In today's fast-paced world', no cheerleading, "
        "no 'let's dive in'. Give one concrete mechanism or architecture question to solve."
    )
    try:
        nudge = generate(prompt).strip()
    except Exception as exc:
        logger.warning("Could not generate LLM learning nudge: %s", exc)
        nudge = f"Review concurrency models and failure recovery patterns for {target_skill}."

    # Combine sections into final digest
    digest = (
        f"DAILY CAREER DIGEST\n\n"
        f"TOP MATCHED OPENINGS\n"
        f"{openings_section}\n\n"
        f"MARKET DEMAND\n"
        f"{skills_section}\n\n"
        f"LEARNING NUDGE\n"
        f"{nudge}"
    )
    return digest
