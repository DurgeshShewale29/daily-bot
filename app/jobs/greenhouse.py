"""Greenhouse public job board API client."""

import logging
from collections.abc import Callable
from typing import Any

import httpx

from app.jobs.html_utils import strip_html_tags
from app.jobs.http_utils import get_with_retry
from app.jobs.models import BoardFetchError, JobPosting

logger = logging.getLogger(__name__)


async def fetch_greenhouse_jobs(
    board_token: str,
    client: httpx.AsyncClient | None = None,
    keep: Callable[[str, str], bool] | None = None,
) -> list[JobPosting]:
    """Fetch active jobs from a company's public Greenhouse board.

    Args:
        board_token: The company's Greenhouse board identifier (e.g. 'cloudflare').
        client: Optional existing AsyncClient instance.
        keep: Optional filter called with (title, location). Postings it rejects are
            dropped before their descriptions are cleaned, which saves time and memory.

    Returns:
        List of normalized JobPosting objects. A posting with no location has
        location "" (the board did not say), not a guessed value.

    Raises:
        BoardFetchError: The board was not found, timed out, or returned bad data.
    """
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    should_close = False

    if client is None:
        client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        should_close = True

    try:
        response = await get_with_retry(client, url)
        if response.status_code == 404:
            logger.warning("Greenhouse board not found: %s", board_token)
            raise BoardFetchError(board_token, "board not found (404)")
        response.raise_for_status()
        data: dict[str, Any] = response.json()
        raw_jobs = data.get("jobs", [])

        postings: list[JobPosting] = []
        for j in raw_jobs:
            title = str(j.get("title") or "").strip()
            loc_data = j.get("location") or {}
            location = str(loc_data.get("name") or "").strip()
            if keep is not None and not keep(title, location):
                continue

            job_id = str(j.get("id"))
            app_url = str(j.get("absolute_url") or "").strip()
            jd_text = strip_html_tags(j.get("content") or "")

            if not title or not jd_text:
                continue

            postings.append(
                JobPosting(
                    id=f"greenhouse:{board_token}:{job_id}",
                    source="greenhouse",
                    company=board_token.replace("-", " ").title(),
                    role=title,
                    location=location,
                    url=app_url,
                    jd_text=jd_text,
                )
            )

        return postings

    except httpx.HTTPStatusError as exc:
        raise BoardFetchError(board_token, f"HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        logger.error("HTTP error fetching Greenhouse board '%s': %s", board_token, type(exc).__name__)
        raise BoardFetchError(board_token, type(exc).__name__) from exc
    except ValueError as exc:
        raise BoardFetchError(board_token, "invalid response") from exc
    finally:
        if should_close:
            await client.aclose()
