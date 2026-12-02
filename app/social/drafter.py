"""Social media post drafting grounded strictly in candidate master resume facts."""

import json
import logging
from typing import Any

from app.llm import generate
from app.resume.tailor import load_master_resume

logger = logging.getLogger(__name__)


def draft_project_post(project_name: str, master_resume_path: Any = None) -> str:
    """Draft a technical, authentic post about a project from the master resume.

    Adheres strictly to AGENTS.md writing rules:
    - Never invent metrics, technologies, or claims.
    - Write like an engineering student: modest, specific, concrete.
    - No filler: cut 'excited to announce', 'thrilled', 'game-changer', 'unprecedented'.
    """
    master = load_master_resume(master_resume_path)
    projects = master.get("projects", [])

    matched_proj = None
    p_lower = project_name.strip().lower()
    for p in projects:
        if p_lower in p.get("name", "").lower():
            matched_proj = p
            break

    if not matched_proj:
        available = ", ".join(p.get("name", "") for p in projects if p.get("name"))
        raise ValueError(f"Project '{project_name}' not found. Available projects: {available}")

    bullets = [b for b in matched_proj.get("bullets", []) if str(b).strip()]
    if not bullets:
        raise ValueError(f"Project '{matched_proj['name']}' has no bullets in master resume.")

    prompt = f"""You are drafting a LinkedIn post for a B.Tech student showcasing an engineering project.

PROJECT DATA (SOURCE OF TRUTH):
Name: {matched_proj.get('name')}
Tech Stack: {', '.join(matched_proj.get('tech_stack', []))}
Key facts and bullets:
{json.dumps(bullets, indent=2)}

WRITING CONSTRAINTS:
- Write exactly 3 to 5 sentences.
- State what you built, the technical challenge solved, and the tools used.
- NEVER invent numbers, metrics, or outcomes that are not in the project data above.
- NO cheerleading, no exclamation marks.
- NO filler openers or closers: Do NOT use 'Excited to share', 'Thrilled to announce', 'Game-changer', 'In today's fast-paced world', or 'Let's connect'.
- Keep vocabulary grounded and authentic.
"""

    post_content = generate(prompt).strip()
    return post_content
