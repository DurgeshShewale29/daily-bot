"""Plain-text job commands: "apply to ROLE at COMPANY", "apply in COMPANY for ROLE", "skip COMPANY".

Rule-based on purpose: no LLM call, no API key, nothing to rate-limit. The parser
only finds roles that are already saved by /jobs. It never searches the web and
never submits anything. Applying still needs the Apply button.
"""

import re
from dataclasses import dataclass
from typing import Any

OPEN_STATUSES = {"discovered", "notified"}

_VERB = re.compile(
    r"^(?P<verb>apply|skip|reject|pass)\b\s*(?:(?:to|for|in|at)\s+)?(?P<body>.+)$",
    re.IGNORECASE,
)
_ROLE_AT_COMPANY = re.compile(r"^(?P<role>.+?)\s+(?:at|in|@)\s+(?P<company>.+)$", re.IGNORECASE)
_COMPANY_FOR_ROLE = re.compile(
    r"^(?:(?:at|in)\s+|@\s*)?(?P<company>.+?)\s+(?:for|as)\s+(?P<role>.+)$",
    re.IGNORECASE,
)
_STOPWORDS = {"the", "and", "for", "role", "job", "position", "with", "a", "an", "of", "in", "at"}
_COMPANY_SUFFIXES = ("technologies", "careers", "company", "labs", "inc", "ltd", "llc")


@dataclass(frozen=True)
class JobCommand:
    """A parsed typed command. `role` is None when the user named only a company."""

    action: str  # "apply" or "skip"
    company: str
    role: str | None

    def describe(self) -> str:
        if self.role:
            return f"{self.role} at {self.company}"
        return self.company


def parse_job_command(text: str) -> JobCommand | None:
    """Return a JobCommand for text like "apply to X at Y", or None if it is not one."""
    cleaned = " ".join((text or "").split())
    verb_match = _VERB.match(cleaned)
    if not verb_match:
        return None

    action = "skip" if verb_match.group("verb").lower() in {"skip", "reject", "pass"} else "apply"
    body = verb_match.group("body").strip(" ,.")
    if not body:
        return None

    role_at = _ROLE_AT_COMPANY.match(body)
    if role_at:
        return JobCommand(action, role_at.group("company").strip(), role_at.group("role").strip())

    company_for = _COMPANY_FOR_ROLE.match(body)
    if company_for:
        return JobCommand(action, company_for.group("company").strip(), company_for.group("role").strip())

    return JobCommand(action, body, None)


def _normalise_company(name: str) -> str:
    """Lowercase, drop punctuation and spaces, and drop common suffixes: "Scale AI" -> "scaleai"."""
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    for suffix in _COMPANY_SUFFIXES:
        if key.endswith(suffix) and len(key) > len(suffix) + 2:
            key = key[: -len(suffix)]
    return key


def _company_matches(query: str, company: str) -> bool:
    wanted = _normalise_company(query)
    have = _normalise_company(company)
    if not wanted or not have:
        return False
    if wanted == have:
        return True
    # Substring match only for longer names, so "app" does not match "applied".
    return len(wanted) >= 4 and (wanted in have or have in wanted)


def _role_terms(role: str) -> list[str]:
    words = re.findall(r"[a-z0-9+#.]+", role.lower())
    return [w for w in words if len(w) >= 3 and w not in _STOPWORDS]


def match_jobs(jobs: list[dict[str, Any]], company: str, role: str | None) -> list[dict[str, Any]]:
    """Saved jobs that are still open and match the company and, if given, every role word."""
    terms = _role_terms(role) if role else []
    matches: list[dict[str, Any]] = []
    for job in jobs:
        if job.get("status") not in OPEN_STATUSES:
            continue
        if not _company_matches(company, str(job.get("company") or "")):
            continue
        job_role = str(job.get("role") or "").lower()
        if terms and not all(term in job_role for term in terms):
            continue
        matches.append(job)
    return matches
