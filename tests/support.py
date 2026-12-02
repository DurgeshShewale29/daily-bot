"""Shared test setup.

Tests must not depend on the private data/master_resume.json, because it is
gitignored and GitHub Actions does not have it. Importing this module points the
resume loader at the committed example resume, so every test reads the same facts.
"""

from pathlib import Path

import app.jobs.preferences as preferences
import app.resume.tailor as tailor

tailor.MASTER_RESUME_PATH = tailor.EXAMPLE_RESUME_PATH
# Tests use the defaults, not a personal data/job_preferences.json.
preferences.PREFERENCES_PATH = Path("data/__no_job_preferences__.json")
