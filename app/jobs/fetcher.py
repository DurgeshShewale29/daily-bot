"""Job discovery, screening against master resume, and ranking engine."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.db import is_job_stored, save_job
from app.jobs.fit import score_job_fit
from app.jobs.greenhouse import fetch_greenhouse_jobs
from app.jobs.lever import fetch_lever_jobs
from app.jobs.locations import is_location_matching
from app.jobs.models import BoardFetchError, JobPosting
from app.jobs.preferences import JobPreferences, load_preferences
from app.jobs.sources import get_target_boards
from app.resume.tailor import load_master_resume, validate_jd_text

logger = logging.getLogger(__name__)

# Greenhouse boards can return several MB of JSON each, and the free Render
# instance has 512 MB of RAM, so only a few download at once.
MAX_CONCURRENT_BOARDS = 6
# Lever's robots.txt asks for a 1 second crawl delay, so Lever sites are fetched
# one at a time with this gap.
LEVER_CRAWL_DELAY_SECONDS = 1.0
# Scoring costs about 0.1s per job. Cap the batch so one /jobs run stays short.
MAX_JOBS_TO_SCORE = 300

# Titles that say entry-level outright. Used to score these first, not to filter.
ENTRY_LEVEL_SIGNALS = [
    "intern",
    "junior",
    "graduate",
    "new grad",
    "associate",
    "apprentice",
    "early career",
    "university",
    "entry level",
    "engineer i",
    "engineer 1",
]

# A title must name an engineering role. "Intern" or "Associate" alone is not enough,
# or "Internal Audit Intern" and "Research Associate, Biology" would pass.
TARGET_ROLE_KEYWORDS = [
    "software",
    "engineer",
    "developer",
    "backend",
    "back end",
    "frontend",
    "front end",
    "full stack",
    "fullstack",
    "python",
    "ai",
    "ml",
    "machine learning",
    "data scientist",
    "sde",
    "swe",
    "programmer",
    "devops",
]

# Exclude senior, management, and non-software engineering titles
EXCLUDE_ROLE_KEYWORDS = [
    "senior",
    "staff",
    "principal",
    "director",
    "head of",
    "vp",
    "vice president",
    "manager",
    "lead",
    # Level II and above usually asks for 2+ years of experience
    "ii",
    "iii",
    "iv",
    # Engineering titles that are not software roles
    "sales engineer",
    "solutions engineer",
    "solutions architect",
    "mechanical",
    "electrical",
    "hardware",
    "recruiter",
    "recruiting",
    "audit",
    "account executive",
    "legal",
]


def _has_phrase(keywords: list[str], text: str, suffixes: str = "s|ing|ship") -> bool:
    """True if any keyword appears in text as a whole word or phrase.

    "ai" does not match "retail" and "intern" does not match "internal". Plurals and
    "-ing"/"-ship" endings are allowed, so "engineering" and "internship" match.
    """
    return any(
        re.search(rf"\b{re.escape(k)}(?:{suffixes})?\b", text) for k in keywords
    )


def is_role_matching(title: str) -> bool:
    """Check if job title is an engineering role suitable for a student and not senior or management."""
    t = title.lower()
    return _has_phrase(TARGET_ROLE_KEYWORDS, t) and not _has_phrase(EXCLUDE_ROLE_KEYWORDS, t)


def _has_entry_level_signal(title: str) -> bool:
    """True if the title itself says intern, junior, graduate, or similar."""
    return _has_phrase(ENTRY_LEVEL_SIGNALS, title.lower(), suffixes="s|ship")


def _keep_posting(title: str, location: str, excluded: tuple[str, ...] = ()) -> bool:
    """Early filter handed to the fetchers so unwanted postings are dropped at once.

    `excluded` holds the user's own title words to drop (from job_preferences.json).
    """
    if excluded and _has_phrase(list(excluded), title.lower()):
        return False
    return is_role_matching(title) and is_location_matching(location)


FetchResult = tuple[list[JobPosting], str | None]
KeepFilter = Callable[[str, str], bool]


async def _fetch_one(
    fetch: Callable[..., Awaitable[list[JobPosting]]],
    board: str,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore | None,
    keep: KeepFilter,
) -> FetchResult:
    """Fetch one board. Returns (jobs, error message). Never raises."""
    try:
        if semaphore is None:
            return await fetch(board, client=client, keep=keep), None
        async with semaphore:
            return await fetch(board, client=client, keep=keep), None
    except BoardFetchError as exc:
        logger.warning("Board fetch failed: %s", exc)
        return [], str(exc)
    except Exception as exc:  # one broken board must not stop the others
        logger.warning("Board fetch failed: %s: %s", board, type(exc).__name__)
        return [], f"{board}: {type(exc).__name__}"


async def _fetch_lever_sites(
    sites: list[str], client: httpx.AsyncClient, keep: KeepFilter
) -> list[FetchResult]:
    """Fetch Lever sites sequentially, honouring the crawl delay in Lever's robots.txt."""
    results: list[FetchResult] = []
    for i, site in enumerate(sites):
        if i:
            await asyncio.sleep(LEVER_CRAWL_DELAY_SECONDS)
        results.append(await _fetch_one(fetch_lever_jobs, site, client, None, keep))
    return results


def _interleave_by_company(jobs: list[JobPosting]) -> list[JobPosting]:
    """Round-robin across companies, keeping each company's order.

    Without this, the first board in the config fills the whole scoring window.
    """
    buckets: dict[str, list[JobPosting]] = {}
    for job in jobs:
        buckets.setdefault(job.company, []).append(job)

    out: list[JobPosting] = []
    queues = list(buckets.values())
    depth = 0
    while queues:
        next_round = []
        for q in queues:
            if depth < len(q):
                out.append(q[depth])
                next_round.append(q)
        queues = next_round
        depth += 1
    return out


@dataclass
class DiscoveryStats:
    """Counts from one discovery run, so the bot can explain an empty result."""

    fetched: int = 0
    candidates: int = 0
    scored: int = 0
    qualifying: int = 0
    best_score: int | None = None


def _screen_and_save(
    all_fetched: list[JobPosting],
    master: dict[str, Any],
    limit: int,
    stats: DiscoveryStats,
    prefs: JobPreferences,
) -> list[JobPosting]:
    """Filter, dedupe, score, rank, and save the best jobs. Blocking; run in a thread."""
    # Filter for target roles and locations, and skip jobs already known.
    candidate_jobs: list[JobPosting] = []
    seen_ids: set[str] = set()
    for job in all_fetched:
        if not _keep_posting(job.role, job.location, prefs.exclude_title_keywords):
            continue
        # Idempotency check: do not rescreen or duplicate stored or already-seen jobs
        if job.id in seen_ids or is_job_stored(job.id):
            continue
        candidate_jobs.append(job)
        seen_ids.add(job.id)

    logger.info("New matching role candidates: %d", len(candidate_jobs))
    stats.candidates = len(candidate_jobs)

    # Entry-level titles first, then spread the window across companies. sort() is
    # stable, so the order inside each group is kept.
    candidate_jobs.sort(key=lambda j: not _has_entry_level_signal(j.role))
    candidate_jobs = _interleave_by_company(candidate_jobs)[:MAX_JOBS_TO_SCORE]

    # In-code screening and scoring
    scored_jobs: list[JobPosting] = []
    for job in candidate_jobs:
        is_valid, _, _signals, skills = validate_jd_text(job.jd_text, master=master)
        if not is_valid:
            continue

        fit = score_job_fit(job.jd_text, skills, master)
        stats.scored += 1
        if stats.best_score is None or fit.score > stats.best_score:
            stats.best_score = fit.score

        job.match_score = fit.score
        job.matched_skills = fit.matched_skills
        job.missing_skills = fit.missing_skills
        job.reasoning = fit.reasoning
        job.risks = fit.risks

        if fit.score >= prefs.min_fit_score:
            scored_jobs.append(job)

    stats.qualifying = len(scored_jobs)

    # Rank by fit score descending, then save the top matches
    scored_jobs.sort(key=lambda j: j.match_score or 0, reverse=True)
    top_matches = scored_jobs[:limit]
    for job in top_matches:
        save_job(job)

    return top_matches


async def discover_and_screen_jobs(
    limit: int = 10,
    master_resume_path: Any = None,
    failed_boards: list[str] | None = None,
    stats: DiscoveryStats | None = None,
) -> list[JobPosting]:
    """Fetch jobs from target boards, screen with in-code matcher, save to DB, and return top matches.

    Args:
        limit: Maximum number of new jobs to return (default: 10).
        master_resume_path: Optional custom path to master resume.
        failed_boards: Optional list that receives one message per board that could
            not be fetched (for example "paytm: ReadTimeout"), so the caller can
            tell the user.
        stats: Optional object that receives counts for the run.

    Returns:
        List of jobs whose fit score reaches the user's min_fit_score, best first.
    """
    stats = stats if stats is not None else DiscoveryStats()
    prefs = load_preferences()  # raises ValueError with a clear message if the file is invalid
    master = load_master_resume(master_resume_path)
    gh_boards, lever_sites = get_target_boards()

    def keep(title: str, location: str) -> bool:
        return _keep_posting(title, location, prefs.exclude_title_keywords)

    semaphore = asyncio.Semaphore(MAX_CONCURRENT_BOARDS)
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
        greenhouse_task = asyncio.gather(
            *[_fetch_one(fetch_greenhouse_jobs, b, client, semaphore, keep) for b in gh_boards]
        )
        lever_task = _fetch_lever_sites(lever_sites, client, keep)
        greenhouse_results, lever_results = await asyncio.gather(greenhouse_task, lever_task)

    all_fetched: list[JobPosting] = []
    for jobs, error in [*greenhouse_results, *lever_results]:
        all_fetched.extend(jobs)
        if error and failed_boards is not None:
            failed_boards.append(error)

    stats.fetched = len(all_fetched)
    logger.info("Postings kept after role and location filter: %d", len(all_fetched))

    # Scoring is CPU-bound and the DB calls block, so keep them off the event loop.
    # Otherwise /health and other updates stall while /jobs runs.
    return await asyncio.to_thread(_screen_and_save, all_fetched, master, limit, stats, prefs)
