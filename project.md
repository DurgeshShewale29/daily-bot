# Daily Bot (`daily-bot`)

A personal, zero-cost career assistant for a B.Tech student, controlled directly from Telegram.

---

## 1. Project Goal

`daily-bot` automates routine job-hunt and career-building tasks while enforcing strict honesty, privacy, and account-safety rules:

1. **Zero Fabrication:** Never invent skills, projects, employers, dates, or metrics. All resume tailoring and social posts are grounded strictly in `data/master_resume.json`.
2. **Human-in-the-Loop Approvals:** Never submit a job application or publish a social post without explicit user confirmation via Telegram buttons.
3. **Account Safety:** Never automate, scrape, or fill forms on LinkedIn, Naukri, or Indeed. Job discovery uses only public company ATS APIs (Greenhouse and Lever).
4. **Zero-Cost Operation:** Built to run entirely on free tiers (Groq free tier with Gemini fallback, Render free web service, GitHub Actions for Playwright, and standard-library/lightweight Python tooling).
5. **Authentic Writing:** Generated reports, digests, and social drafts avoid generic AI filler, exaggerated positivity, and unverified claims.

---

## 2. Core Features

1. **Job Discovery & Screening (`/jobs`)**
   - Fetches live openings from 47 public **Greenhouse** (`boards-api.greenhouse.io`) and **Lever** (`api.lever.co/v0/postings`) company boards listed in `app/jobs/sources.py`. Greenhouse boards download up to 6 at a time. Lever sites download one at a time, 1 second apart, as its `robots.txt` asks. Each request has a 30 second timeout and one retry.
   - Keeps only roles in **India, Japan, the US and the UK** (`app/jobs/locations.py`). A posting with several locations passes if one qualifies. A bare "Remote" passes. A posting with no location is shown as "location not listed" and is not guessed.
   - Title filter: must name an engineering role (`software`, `engineer`, `developer`, `backend`, `frontend`, `full stack`, `python`, `ai`, `ml` and similar). "Intern" or "Associate" alone is not enough. Senior, management, level II and above, and non-software engineering titles (sales, solutions, mechanical, hardware) are excluded. Whole-word matching, so `ai` does not match "retail".
   - Rejected postings are dropped inside the fetchers, before their descriptions are cleaned.
   - Entry-level titles (intern, junior, graduate, new grad) are scored first. Candidates are then interleaved across companies so one board cannot fill the window, and at most 300 are scored per run. Scoring runs in a worker thread so `/health` and other updates are not blocked.
   - Fit score (`app/jobs/fit.py`) builds on the resume tailor's skill coverage with two caps. A JD that names fewer than 4 recognisable skills, or matches fewer than 3, cannot score above 55. A JD asking for more experience than the resume shows is capped at 50. Only roles at fit 60 or above are shown. The score measures skill overlap, not preference, so it can still rank a poor-fit role highly.
   - Optional personal profile `data/job_preferences.json` (gitignored; example in `data/job_preferences.example.json`) sets `min_fit_score` and `exclude_title_keywords`. An invalid file is reported in Telegram. Tests never read it (`tests/support.py`).
   - Tests use the committed example resume (`tests/support.py`), never the private one. CI (`.github/workflows/ci.yml`) runs the unit tests on every push.
   - Screens and scores candidates in-code against `data/master_resume.json` without burning LLM quota, deduplicates against the database, and presents top matches in Telegram with **Apply** and **Skip** buttons.
   - Boards that time out or return 404 are listed in a message after the results, so missing jobs are not mistaken for "no jobs".
   - Sources not used: LinkedIn, Naukri and Indeed (forbidden by `AGENTS.md`). Many Indian startups are not on Greenhouse or Lever, so India listings are limited.

2. **Anti-Hallucination Resume Tailoring (`/tailor`)**
   - Accepts a pasted job description or an uploaded `.txt` file (`<= 100 KB`).
   - Validates that the input is a real job description (minimum 40 words, 250 characters, JD signal words, and known tech keywords).
   - Strips personal contact details (phone, email, links) before sending resume data to the LLM.
   - Reorders and rewords bullets using the LLM, then runs in-code verification to drop any unverified skills, employers, or projects and flag novel words.
   - Computes an honest match score (required skills weighted 2x, degree/experience caps and risk notes) and renders a single-page, text-selectable, ATS-friendly PDF using **ReportLab**.

3. **Approved Job Applications (`app/apply/` + GitHub Actions)**
   - Clicking **Apply** on a job card updates its status to `approved` and generates a tailored resume PDF for that specific JD.
   - Heavy browser automation (**Playwright**) is isolated from the lightweight web server and runs in `.github/workflows/apply.yml` on GitHub Actions, supporting dry-run mode and verification screenshots before submission.

4. **Daily Career Digest (`/digest`)**
   - Generates a structured 3-part summary:
     1. **Top Matched Openings** from recently screened jobs with match scores and direct links.
     2. **Market Demand** highlighting recurring missing skills across recent roles.
     3. **Learning Nudge** providing a focused technical or system-design prompt.

5. **Grounded Social Media Drafting (`/draft <project>`)**
   - Drafts a concise 3–5 sentence LinkedIn post about a specific project from `data/master_resume.json`.
   - Enforces grounded, modest engineering copy (no buzzwords or filler openers) and presents **Approve Draft** / **Discard** buttons in Telegram. Approved drafts are stored in the database for manual posting without risking social accounts.

---

## 3. Architecture

```text
Telegram User
     │
     ▼  (Webhook POST /telegram/webhook or scripts/run_polling.py)
FastAPI / Polling Loop (app/main.py, app/bot/handlers.py)
     │  - Verifies secret token & ALLOWED_USER_ID
     │  - Dispatches webhook updates via BackgroundTasks (<50ms 200 OK)
     │
     ├──► Job Finder (app/jobs/) ──────► Greenhouse & Lever Public APIs
     ├──► Resume Tailor (app/resume/) ─► In-code verifier + ReportLab PDF
     ├──► Career Digest (app/digest/) ─► Aggregated DB insights + LLM nudge
     ├──► Social Drafter (app/social/) ──► Grounded post + approval workflow
     │
     ├──► LLM Wrapper (app/llm.py) ────► Groq (openai/gpt-oss-120b) ──► Gemini fallback
     └──► Storage (app/db.py) ─────────► SQLite (data/tailored_resumes.db)

GitHub Actions (.github/workflows/apply.yml)
     └──► Playwright Form Filler (app/apply/form_filler.py)
```

---

## 4. Project Structure

```text
daily-bot/
├── .env.example                 # Environment variable template (secrets excluded from git)
├── .gitignore
├── .github/
│   └── workflows/
│       ├── apply.yml            # GitHub Actions workflow for Playwright application runner
│       └── ci.yml               # Runs the unit tests on every push and pull request
├── AGENTS.md                    # Project rules, safety constraints, writing & UI standards
├── README.md                    # Quick-start setup and command reference
├── project.md                   # Full project documentation, structure, and goals
├── requirements.txt             # Core dependencies (fastapi, uvicorn, httpx, reportlab)
│
├── app/
│   ├── __init__.py
│   ├── main.py                  # FastAPI app: /, /health, and /telegram/webhook
│   ├── config.py                # Settings loader from environment / .env
│   ├── db.py                    # SQLite schema & CRUD (resumes, jobs, social_drafts)
│   ├── llm.py                   # Single LLM wrapper (Groq primary, Gemini fallback, retries, counter)
│   │
│   ├── bot/
│   │   ├── __init__.py
│   │   ├── intents.py           # Rule-based parser for typed "apply to..." and "skip..." commands
│   │   └── handlers.py          # Command routing, state timeout, inline callbacks, secret redaction
│   │
│   ├── jobs/
│   │   ├── __init__.py
│   │   ├── models.py            # JobPosting dataclass, BoardFetchError
│   │   ├── sources.py           # Target Greenhouse boards and Lever sites (checked 2026-11-26)
│   │   ├── greenhouse.py        # Greenhouse public board API fetcher
│   │   ├── lever.py             # Lever public postings API fetcher
│   │   ├── http_utils.py        # GET with one retry on timeouts and connection errors
│   │   ├── locations.py         # India / Japan / US / UK location filter
│   │   ├── html_utils.py        # Standard-library HTML-to-text cleaner
│   │   ├── fit.py               # Fit score with caps for thin signals and experience gaps
│   │   └── fetcher.py           # Discovery, role filter, in-code scoring, ranking, failure reporting
│   │
│   ├── resume/
│   │   ├── __init__.py
│   │   ├── skills_config.py     # Canonical skill aliases, subsumption rules, tech stack matching
│   │   ├── tailor.py            # JD validation, PII sanitization, LLM tailoring, match scoring
│   │   └── render.py            # Single-page ATS PDF generator using ReportLab
│   │
│   ├── apply/
│   │   ├── __init__.py
│   │   └── form_filler.py       # Playwright form filler for Greenhouse/Lever (dry-run & screenshots)
│   │
│   ├── digest/
│   │   ├── __init__.py
│   │   └── digest.py            # 3-section daily career digest generator
│   │
│   └── social/
│       ├── __init__.py
│       └── drafter.py           # Project-grounded social post generator
│
├── data/
│   ├── master_resume.example.json
│   ├── master_resume.json       # Source of truth for candidate facts (gitignored/private)
│   ├── sample_jd.txt            # Sample backend JD for testing
│   ├── sample_jd_java.txt       # Sample Java JD for testing
│   ├── tailored_resumes.db      # SQLite database (auto-created)
│   └── tailored_resumes/        # Generated tailored PDF outputs
│
├── scripts/
│   ├── run_polling.py           # Local Telegram polling runner (no tunnel required)
│   ├── set_webhook.py           # Register or inspect Telegram webhook URL
│   ├── test_tailor.py           # CLI test for JD tailoring and PDF rendering
│   └── self_test.py             # End-to-end verification across all 5 modules
│
└── tests/
    ├── test_digest.py           # Unit tests for daily digest and /digest command
    ├── support.py               # Points the resume loader at the committed example for all tests
    ├── test_fit.py              # Unit tests for fit caps, company interleaving, empty-result messages
    ├── test_intents.py          # Unit tests for typed apply/skip commands and their safety rules
    ├── test_jobs.py             # Unit tests for Greenhouse/Lever fetchers, ranking, callbacks
    ├── test_llm.py              # Unit tests for Groq/Gemini wrapper, retries, fallback, /ask
    ├── test_polling.py          # Unit tests for message handler auth and routing
    ├── test_social.py           # Unit tests for social drafting and approval callbacks
    ├── test_tailor.py           # Unit tests for JD validation, scoring, anti-hallucination, PDF
    └── test_webhook.py          # Unit tests for /health and webhook secret verification
```

---

## 5. Database Schema (`app/db.py`)

SQLite (`data/tailored_resumes.db`) stores three tables:

1. **`tailored_resumes`**: `id`, `created_at`, `company`, `role`, `jd_text`, `match_score`, `matched_skills`, `missing_skills`, `reasoning`, `risks`, `pdf_path`, `warnings`.
2. **`jobs`**: `id` (e.g. `greenhouse:cloudflare:12345` or `lever:palantir:<uuid>`), `source`, `company`, `role`, `location` (empty if the board did not list one), `url`, `jd_text`, `match_score`, `matched_skills`, `missing_skills`, `reasoning`, `risks`, `status` (`discovered`, `notified`, `skipped`, `approved`, `applied`), `discovered_at`.
3. **`social_drafts`**: `id`, `created_at`, `project_name`, `content`, `platform`, `status` (`draft`, `approved`, `discarded`).

*(Note: For stateless cloud hosting on Render's free tier where local disk is ephemeral, `app/db.py` is structured to be swapped to a free external database such as Neon, Supabase, or Turso.)*

---

## 6. Telegram Commands & Interactive Controls

| Command | Behavior |
| :--- | :--- |
| `/start` | Displays bot overview and command list |
| `/ping` | Instant connectivity check (replies `pong`) |
| `/jobs` | Fetches and screens entry-level engineering roles in India, Japan, the US and the UK from Greenhouse & Lever; sends cards with **Apply** / **Skip** buttons, then lists any boards that could not be fetched. Takes a few minutes: 3.5 minutes on a ~200 KB/s connection, not measured on Render. |
| `/tailor` | Prompts for a JD (pasted text or `.txt` file, 10-minute state timeout) and returns match report + 1-page PDF |
| `/digest` | Sends today's 3-part career digest |
| `/draft <project>` | Drafts a grounded post for a project from `master_resume.json` with **Approve Draft** / **Discard** buttons |
| `/ask <prompt>` | Queries the LLM career assistant directly |
| `apply to <role> at <company>` / `apply in <company> for <role>` | Rule-based (no LLM). Finds a saved job from `/jobs` and shows its card. Approval is the **Apply** tap, as in `AGENTS.md`. |
| `skip <company>` | Rule-based. Skips one clear match. Ambiguous matches change nothing. |
| `/cancel` | Clears the active multi-step command state |

---

## 7. Security, Privacy & Reliability Guardrails

- **User Allowlist:** Only messages and callback queries from `ALLOWED_USER_ID` are processed.
- **Webhook Verification:** `/telegram/webhook` validates `X-Telegram-Bot-Api-Secret-Token` using constant-time `hmac.compare_digest` and processes updates in `BackgroundTasks` to avoid Telegram retry loops.
- **Secret Redaction:** `redact_secrets()` strips bot tokens, webhook secrets, and API keys from error messages before sending to Telegram.
- **PII Protection:** `sanitize_master_for_llm()` removes candidate email, phone, and profile URLs from LLM prompts.
- **File Upload Guard:** `/tailor` accepts `.txt` files only and rejects files larger than 100 KB.
- **Rate-Limit Handling:** `app/llm.py` implements exponential backoff retries on `429`/`5xx`, a daily soft-limit counter (`LLM_DAILY_SOFT_LIMIT`), auto-routing of decommissioned Groq model IDs to `openai/gpt-oss-120b`, and automatic failover to Gemini.

---

## 8. Setup, Running & Verification

### Environment Variables (`.env.example`)
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_WEBHOOK_SECRET`
- `LLM_PROVIDER` (`groq` or `gemini`)
- `GROQ_API_KEY`, `GROQ_MODEL` (default `openai/gpt-oss-120b`)
- `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-2.0-flash`)
- `LLM_DAILY_SOFT_LIMIT` (default `50`)
- `PUBLIC_URL`, `ALLOWED_USER_ID`

### Common Commands
```bash
# Run web server (webhook + /health)
uvicorn app.main:app --host 0.0.0.0 --port 8000

# Run bot locally in polling mode (no tunnel needed)
python scripts/run_polling.py

# Run all unit tests
python -m unittest discover tests -v

# Run CLI resume tailoring test
python scripts/test_tailor.py data/sample_jd.txt

# Run full end-to-end self-test across all 5 modules
python scripts/self_test.py
```
