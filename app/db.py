"""Local SQLite storage for tailored resumes and application history."""

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from contextlib import contextmanager

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "tailored_resumes.db"


@contextmanager
def get_db_connection():
    """Create, yield, and reliably close SQLite connection."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Initialize database tables."""
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tailored_resumes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                company TEXT,
                role TEXT,
                jd_text TEXT NOT NULL,
                match_score INTEGER NOT NULL,
                matched_skills TEXT NOT NULL,
                missing_skills TEXT NOT NULL,
                reasoning TEXT,
                risks TEXT,
                pdf_path TEXT NOT NULL,
                warnings TEXT
            )
            """
        )
        try:
            conn.execute("ALTER TABLE tailored_resumes ADD COLUMN risks TEXT")
        except sqlite3.OperationalError:
            pass

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                company TEXT NOT NULL,
                role TEXT NOT NULL,
                location TEXT,
                url TEXT NOT NULL,
                jd_text TEXT NOT NULL,
                match_score INTEGER,
                matched_skills TEXT,
                missing_skills TEXT,
                reasoning TEXT,
                risks TEXT,
                status TEXT NOT NULL DEFAULT 'discovered',
                discovered_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS social_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                project_name TEXT,
                content TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT 'linkedin',
                status TEXT NOT NULL DEFAULT 'draft'
            )
            """
        )
        conn.commit()


def save_tailored_resume(
    jd_text: str,
    match_score: int,
    matched_skills: list[str],
    missing_skills: list[str],
    reasoning: str,
    pdf_path: str,
    warnings: list[str] | None = None,
    company: str = "",
    role: str = "",
    risks: str | None = None,
) -> int:
    """Save tailored resume record and return record ID."""
    init_db()
    now = datetime.now().isoformat()
    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO tailored_resumes (
                created_at, company, role, jd_text, match_score,
                matched_skills, missing_skills, reasoning, risks, pdf_path, warnings
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now,
                company,
                role,
                jd_text,
                match_score,
                json.dumps(matched_skills),
                json.dumps(missing_skills),
                reasoning,
                risks or "",
                pdf_path,
                json.dumps(warnings or []),
            ),
        )
        conn.commit()
        return cursor.lastrowid or 0


def get_tailored_resumes(limit: int = 10) -> list[dict[str, Any]]:
    """Retrieve recent tailored resumes."""
    init_db()
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at, company, role, match_score,
                   matched_skills, missing_skills, reasoning, risks, pdf_path, warnings
            FROM tailored_resumes
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        result = []
        for r in rows:
            result.append(
                {
                    "id": r["id"],
                    "created_at": r["created_at"],
                    "company": r["company"],
                    "role": r["role"],
                    "match_score": r["match_score"],
                    "matched_skills": json.loads(r["matched_skills"]),
                    "missing_skills": json.loads(r["missing_skills"]),
                    "reasoning": r["reasoning"],
                    "risks": r["risks"] if "risks" in r.keys() else "",
                    "pdf_path": r["pdf_path"],
                    "warnings": json.loads(r["warnings"]) if r["warnings"] else [],
                }
            )
        return result


def is_job_stored(job_id: str) -> bool:
    """Check if job id already exists in database."""
    init_db()
    with get_db_connection() as conn:
        row = conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return row is not None


def save_job(job: Any) -> bool:
    """Save discovered job posting to database. Returns True if inserted, False if existed."""
    init_db()
    with get_db_connection() as conn:
        try:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, source, company, role, location, url, jd_text,
                    match_score, matched_skills, missing_skills, reasoning,
                    risks, status, discovered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.id,
                    job.source,
                    job.company,
                    job.role,
                    job.location,
                    job.url,
                    job.jd_text,
                    job.match_score,
                    json.dumps(job.matched_skills),
                    json.dumps(job.missing_skills),
                    job.reasoning or "",
                    job.risks or "",
                    job.status or "discovered",
                    job.discovered_at,
                ),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            # Already exists (idempotent)
            return False


def get_job(job_id: str) -> dict[str, Any] | None:
    """Retrieve single job by id."""
    init_db()
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, source, company, role, location, url, jd_text,
                   match_score, matched_skills, missing_skills, reasoning,
                   risks, status, discovered_at
            FROM jobs WHERE id = ?
            """,
            (job_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "source": row["source"],
            "company": row["company"],
            "role": row["role"],
            "location": row["location"],
            "url": row["url"],
            "jd_text": row["jd_text"],
            "match_score": row["match_score"],
            "matched_skills": json.loads(row["matched_skills"]) if row["matched_skills"] else [],
            "missing_skills": json.loads(row["missing_skills"]) if row["missing_skills"] else [],
            "reasoning": row["reasoning"],
            "risks": row["risks"],
            "status": row["status"],
            "discovered_at": row["discovered_at"],
        }


def get_recent_jobs(limit: int = 10, min_score: int = 0) -> list[dict[str, Any]]:
    """Retrieve recent screened jobs ordered by match score and recency."""
    init_db()
    with get_db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, source, company, role, location, url, jd_text,
                   match_score, matched_skills, missing_skills, reasoning,
                   risks, status, discovered_at
            FROM jobs
            WHERE match_score >= ?
            ORDER BY match_score DESC, discovered_at DESC
            LIMIT ?
            """,
            (min_score, limit),
        ).fetchall()
        result = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "source": row["source"],
                    "company": row["company"],
                    "role": row["role"],
                    "location": row["location"],
                    "url": row["url"],
                    "jd_text": row["jd_text"],
                    "match_score": row["match_score"],
                    "matched_skills": json.loads(row["matched_skills"]) if row["matched_skills"] else [],
                    "missing_skills": json.loads(row["missing_skills"]) if row["missing_skills"] else [],
                    "reasoning": row["reasoning"],
                    "risks": row["risks"],
                    "status": row["status"],
                    "discovered_at": row["discovered_at"],
                }
            )
        return result


def update_job_status(job_id: str, status: str) -> bool:
    """Update status of a job (e.g. 'notified', 'skipped', 'approved', 'applied')."""
    init_db()
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE jobs SET status = ? WHERE id = ?",
            (status, job_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def save_social_draft(project_name: str, content: str, platform: str = "linkedin") -> int:
    """Save generated social media post draft and return draft ID."""
    init_db()
    now = datetime.now().isoformat()
    with get_db_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO social_drafts (created_at, project_name, content, platform, status)
            VALUES (?, ?, ?, ?, 'draft')
            """,
            (now, project_name, content, platform),
        )
        conn.commit()
        return cursor.lastrowid or 0


def get_social_draft(draft_id: int) -> dict[str, Any] | None:
    """Retrieve social media draft by ID."""
    init_db()
    with get_db_connection() as conn:
        row = conn.execute(
            """
            SELECT id, created_at, project_name, content, platform, status
            FROM social_drafts WHERE id = ?
            """,
            (draft_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "created_at": row["created_at"],
            "project_name": row["project_name"],
            "content": row["content"],
            "platform": row["platform"],
            "status": row["status"],
        }


def update_social_draft_status(draft_id: int, status: str) -> bool:
    """Update status of social draft (e.g. 'approved', 'cancelled', 'published')."""
    init_db()
    with get_db_connection() as conn:
        cursor = conn.execute(
            "UPDATE social_drafts SET status = ? WHERE id = ?",
            (status, draft_id),
        )
        conn.commit()
        return cursor.rowcount > 0
