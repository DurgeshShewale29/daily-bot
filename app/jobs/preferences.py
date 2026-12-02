"""Your job preferences, read from data/job_preferences.json when that file exists.

The file is gitignored (data/*.json) because it describes your job search. Copy
data/job_preferences.example.json to start. Missing file means the defaults.
An invalid file raises ValueError with a clear message, so /jobs tells you what
to fix instead of silently ignoring your settings.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PREFERENCES_PATH = Path("data/job_preferences.json")
DEFAULT_MIN_FIT_SCORE = 60


@dataclass(frozen=True)
class JobPreferences:
    """Settings that change what /jobs shows."""

    min_fit_score: int = DEFAULT_MIN_FIT_SCORE
    # Titles containing any of these words are dropped, e.g. "sales", "clearance".
    exclude_title_keywords: tuple[str, ...] = ()


def _parse(data: Any, source: Path) -> JobPreferences:
    if not isinstance(data, dict):
        raise ValueError(f"{source} must contain a JSON object, for example {{\"min_fit_score\": 60}}.")

    min_fit = data.get("min_fit_score", DEFAULT_MIN_FIT_SCORE)
    if isinstance(min_fit, bool) or not isinstance(min_fit, int) or not 0 <= min_fit <= 100:
        raise ValueError(f"min_fit_score in {source} must be a whole number from 0 to 100.")

    excluded = data.get("exclude_title_keywords", [])
    if not isinstance(excluded, list) or not all(isinstance(k, str) and k.strip() for k in excluded):
        raise ValueError(f"exclude_title_keywords in {source} must be a list of non-empty words.")

    return JobPreferences(
        min_fit_score=min_fit,
        exclude_title_keywords=tuple(k.strip().lower() for k in excluded),
    )


def load_preferences(path: Path | None = None) -> JobPreferences:
    """Load preferences from the JSON file, or return the defaults if it does not exist."""
    source = path or PREFERENCES_PATH
    if not source.is_file():
        return JobPreferences()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{source} is not valid JSON (line {exc.lineno}): {exc.msg}.") from exc
    except OSError as exc:
        raise ValueError(f"Could not read {source}: {type(exc).__name__}.") from exc
    return _parse(data, source)
