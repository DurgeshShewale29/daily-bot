"""LLM wrapper supporting Groq and Google Gemini APIs with automatic fallback."""

import datetime
import logging
import time
from typing import Any

import httpx

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class _DailyCallCounter:
    """In-memory daily call counter to avoid exceeding free-tier limits."""

    def __init__(self) -> None:
        self._date = datetime.date.today()
        self._count = 0

    def increment_and_check(self, limit: int) -> int:
        today = datetime.date.today()
        if today != self._date:
            self._date = today
            self._count = 0
        self._count += 1
        if self._count > limit:
            logger.warning(
                "Daily LLM call soft limit exceeded: %d calls today (soft limit: %d)",
                self._count,
                limit,
            )
        return self._count

    def get_count(self) -> int:
        today = datetime.date.today()
        if today != self._date:
            self._date = today
            self._count = 0
        return self._count

    def reset_for_tests(self) -> None:
        self._date = datetime.date.today()
        self._count = 0


call_counter = _DailyCallCounter()


def _generate_groq(prompt: str, system: str | None, settings: Settings) -> str:
    """Generate text using Groq's OpenAI-compatible API."""
    if not settings.groq_api_key:
        raise ValueError("GROQ_API_KEY is not set. Please set GROQ_API_KEY in .env.")

    raw_model = settings.groq_model or "openai/gpt-oss-120b"
    # Auto-migrate decommissioned models to the active 120B model on Groq
    deprecated_models = {
        "llama-3.3-70b-versatile",
        "llama-3.1-70b-versatile",
        "llama-3.1-8b-instant",
        "llama3-70b-8192",
        "llama3-8b-8192",
    }
    if raw_model in deprecated_models:
        logger.info(
            "Groq model '%s' is decommissioned; routing to 'openai/gpt-oss-120b'.",
            raw_model,
        )
        model = "openai/gpt-oss-120b"
    else:
        model = raw_model

    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.groq_api_key}",
        "Content-Type": "application/json",
        "User-Agent": "DailyBot/1.0",
    }

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
    }

    max_retries = 3
    base_delay = 1.0

    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=30.0) as client:
                response = client.post(url, json=payload, headers=headers)

                if response.status_code == 429 or response.status_code in {500, 502, 503, 504}:
                    if attempt < max_retries:
                        retry_after = response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            delay = float(retry_after)
                        else:
                            delay = base_delay * (2 ** attempt)
                        logger.warning(
                            "Groq API returned status %d. Retrying in %.1fs (attempt %d/%d)...",
                            response.status_code,
                            delay,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(delay)
                        continue
                    raise RuntimeError(
                        f"Groq API failed with status {response.status_code} after {max_retries} retries."
                    )

                response.raise_for_status()
                data = response.json()
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError("Groq API returned no choices.")

                message = choices[0].get("message") or {}
                content = message.get("content", "")
                if not content:
                    raise RuntimeError("Groq API choice returned empty content.")

                return content.strip()

        except httpx.TimeoutException:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                logger.warning(
                    "Groq API call timed out. Retrying in %.1fs (attempt %d/%d)...",
                    delay,
                    attempt + 1,
                    max_retries,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(
                f"Groq API call timed out after {max_retries} retries."
            ) from None

        except httpx.HTTPStatusError as exc:
            detail = ""
            try:
                err_data = exc.response.json()
                detail = err_data.get("error", {}).get("message", "")
            except Exception:
                detail = exc.response.text[:200]
            raise RuntimeError(
                f"Groq API error ({exc.response.status_code}): {detail}"
            ) from None

        except httpx.HTTPError as exc:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Groq network error: {type(exc).__name__}") from None

    raise RuntimeError("Groq API call failed after retries.")


def _generate_gemini(prompt: str, system: str | None, settings: Settings) -> str:
    """Generate text using Google Gemini API."""
    if not settings.gemini_api_key:
        raise ValueError("GEMINI_API_KEY is not set. Please set GEMINI_API_KEY in .env.")

    if not settings.gemini_model:
        raise ValueError(
            "GEMINI_MODEL is not set. Please set GEMINI_MODEL (e.g. gemini-2.0-flash)."
        )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent"
    )
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": settings.gemini_api_key,
    }

    payload: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ]
    }
    if system:
        payload["systemInstruction"] = {
            "parts": [{"text": system}],
        }

    max_retries = 3
    base_delay = 1.0

    for attempt in range(max_retries + 1):
        try:
            with httpx.Client(timeout=30.0) as client:
                response = client.post(url, json=payload, headers=headers)

                if response.status_code == 429 or response.status_code in {500, 502, 503, 504}:
                    if attempt < max_retries:
                        retry_after = response.headers.get("Retry-After")
                        if retry_after and retry_after.isdigit():
                            delay = float(retry_after)
                        else:
                            delay = base_delay * (2 ** attempt)
                        logger.warning(
                            "Gemini API returned status %d. Retrying in %.1fs (attempt %d/%d)...",
                            response.status_code,
                            delay,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(delay)
                        continue
                    raise RuntimeError(
                        f"Gemini API failed with status {response.status_code} after {max_retries} retries."
                    )

                response.raise_for_status()
                data = response.json()

                candidates = data.get("candidates") or []
                if not candidates:
                    raise RuntimeError("Gemini API returned no candidates.")

                candidate = candidates[0]
                content = candidate.get("content") or {}
                parts = content.get("parts") or []
                if not parts:
                    raise RuntimeError("Gemini API candidate has no content parts.")

                text = parts[0].get("text", "")
                return text.strip()

        except httpx.TimeoutException:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                logger.warning(
                    "Gemini API call timed out. Retrying in %.1fs (attempt %d/%d)...",
                    delay,
                    attempt + 1,
                    max_retries,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(
                f"Gemini API call timed out after {max_retries} retries."
            ) from None

        except httpx.HTTPStatusError as exc:
            detail = ""
            try:
                err_data = exc.response.json()
                detail = err_data.get("error", {}).get("message", "")
            except Exception:
                detail = exc.response.text[:200]
            raise RuntimeError(
                f"Gemini API error ({exc.response.status_code}): {detail}"
            ) from None

        except httpx.HTTPError as exc:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Gemini network error: {type(exc).__name__}") from None

    raise RuntimeError("Gemini API call failed after retries.")


def generate(prompt: str, system: str | None = None) -> str:
    """Generate text using configured LLM provider (Groq or Gemini) with automatic fallback.

    Args:
        prompt: User prompt to send to the model.
        system: Optional system instruction.

    Returns:
        Generated text response.
    """
    settings = get_settings()
    call_counter.increment_and_check(settings.llm_daily_soft_limit)

    provider = settings.llm_provider

    if provider == "groq":
        try:
            return _generate_groq(prompt, system, settings)
        except Exception as exc:
            if settings.gemini_api_key and settings.gemini_model:
                logger.warning(
                    "Groq generation failed (%s). Falling back to Gemini...", exc
                )
                return _generate_gemini(prompt, system, settings)
            raise

    # Default to Gemini
    try:
        return _generate_gemini(prompt, system, settings)
    except Exception as exc:
        if settings.groq_api_key:
            logger.warning(
                "Gemini generation failed (%s). Falling back to Groq...", exc
            )
            return _generate_groq(prompt, system, settings)
        raise
