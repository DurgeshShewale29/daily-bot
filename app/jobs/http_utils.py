"""Small HTTP helper shared by the job board fetchers."""

import asyncio

import httpx


async def get_with_retry(
    client: httpx.AsyncClient,
    url: str,
    retries: int = 1,
    delay_seconds: float = 1.0,
) -> httpx.Response:
    """GET a URL, retrying once on timeouts and connection errors.

    Raises the last httpx error if every attempt fails. HTTP status codes are
    not retried here; the caller decides what a 404 or 500 means.
    """
    last_exc: httpx.TransportError | None = None
    for attempt in range(retries + 1):
        try:
            return await client.get(url)
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(delay_seconds)
    assert last_exc is not None
    raise last_exc
