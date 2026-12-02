"""Data models for job postings and discovery."""

from dataclasses import dataclass, field
from datetime import datetime


class BoardFetchError(Exception):
    """A company board could not be fetched. The message says which board and why."""

    def __init__(self, board: str, reason: str) -> None:
        super().__init__(f"{board}: {reason}")
        self.board = board
        self.reason = reason


@dataclass
class JobPosting:
    """Normalized job posting record across ATS sources."""

    id: str  # e.g. "greenhouse:cloudflare:12345" or "lever:palantir:uuid"
    source: str  # "greenhouse" or "lever"
    company: str
    role: str
    location: str
    url: str
    jd_text: str
    discovered_at: str = field(default_factory=lambda: datetime.now().isoformat())
    match_score: int | None = None
    matched_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    reasoning: str | None = None
    risks: str | None = None
    status: str = "discovered"  # "discovered", "notified", "skipped", "approved", "applied"
