"""Lever public postings API client."""

import logging
from collections.abc import Callable
from typing import Any

import httpx

from app.jobs.html_utils import strip_html_tags
from app.jobs.http_utils import get_with_retry
from app.jobs.models import BoardFetchError, JobPosting

logger = logging.getLogger(__name__)


async def fetch_lever_jobs(
    site_slug: str,
    client: httpx.AsyncClient | None = None,
    keep: Callable[[str, str], bool] | None = None,
) -> list[JobPosting]:
    """Fetch active jobs from a company's public Lever postings API.

    Args:
        site_slug: The company's Lever site identifier (e.g. 'palantir').
        client: Optional existing AsyncClient instance.
        keep: Optional filter called with (title, location). Postings it rejects are
            dropped before their descriptions are assembled.

    Returns:
        List of normalized JobPosting objects. A posting with no location has
        location "" (the site did not say), not a guessed value.

    Raises:
        BoardFetchError: The site was not found, timed out, or returned bad data.
    """
    url = f"https://api.lever.co/v0/postings/{site_slug}?mode=json"
    should_close = False

    if client is None:
        client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        should_close = True

    try:
        response = await get_with_retry(client, url)
        if response.status_code == 404:
            logger.warning("Lever site not found: %s", site_slug)
            raise BoardFetchError(site_slug, "site not found (404)")
        response.raise_for_status()
        raw_jobs: list[dict[str, Any]] = response.json()

        postings: list[JobPosting] = []
        for post in raw_jobs:
            title = str(post.get("text") or "").strip()
            cats = post.get("categories") or {}
            location = str(
                cats.get("location") or ", ".join(cats.get("allLocations") or [])
            ).strip()
            if keep is not None and not keep(title, location):
                continue

            post_id = str(post.get("id"))
            app_url = str(post.get("hostedUrl") or post.get("applyUrl") or "").strip()

            # Assemble clean JD text from plain descriptions and lists
            jd_parts: list[str] = []
            if post.get("descriptionPlain"):
                jd_parts.append(str(post["descriptionPlain"]).strip())
            elif post.get("description"):
                jd_parts.append(strip_html_tags(str(post["description"])))

            lists = post.get("lists") or []
            for lst in lists:
                header = lst.get("text")
                content = lst.get("content")
                if header:
                    jd_parts.append(f"\n{header}:")
                if content:
                    jd_parts.append(strip_html_tags(str(content)))

            if post.get("additionalPlain"):
                jd_parts.append(str(post["additionalPlain"]).strip())

            jd_text = "\n".join(part for part in jd_parts if part).strip()
            if not title or not jd_text:
                continue

            postings.append(
                JobPosting(
                    id=f"lever:{site_slug}:{post_id}",
                    source="lever",
                    company=site_slug.replace("-", " ").title(),
                    role=title,
                    location=location,
                    url=app_url,
                    jd_text=jd_text,
                )
            )

        return postings

    except httpx.HTTPStatusError as exc:
        raise BoardFetchError(site_slug, f"HTTP {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        logger.error("HTTP error fetching Lever site '%s': %s", site_slug, type(exc).__name__)
        raise BoardFetchError(site_slug, type(exc).__name__) from exc
    except ValueError as exc:
        raise BoardFetchError(site_slug, "invalid response") from exc
    finally:
        if should_close:
            await client.aclose()
