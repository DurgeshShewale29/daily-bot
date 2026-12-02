# Daily Bot

A personal career assistant for a B.Tech student, controlled from Telegram.

## Requirements

- Python 3.11+

## Local Setup

1. **Create virtual environment:**
   ```bash
   python -m venv .venv
   ```

2. **Activate virtual environment:**
   - Windows PowerShell:
     ```powershell
     .\.venv\Scripts\Activate.ps1
     ```
   - Windows Command Prompt:
     ```cmd
     .venv\Scripts\activate.bat
     ```
   - Linux / macOS:
     ```bash
     source .venv/bin/activate
     ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Set environment variables:**
   ```bash
   cp .env.example .env
   ```

## Running the App

Run the development server on port 8000:
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Or using the virtual environment's Python directly:
```bash
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

## Health Check

Verify the service is running:
- Open in browser or curl:
  ```bash
  curl http://127.0.0.1:8000/health
  ```
- Expected response: `ok`

## Local Development (Polling Mode)

Run the bot locally without requiring tunnels or public URLs:
```bash
python scripts/run_polling.py
```

## Resume Tailoring

1. Copy and fill your master resume:
   ```bash
   cp data/master_resume.example.json data/master_resume.json
   ```
2. In Telegram, send `/tailor` to the bot.
3. When prompted, send the job description as text or upload a `.txt` file.
4. The bot returns a match score with gap analysis, then delivers your ATS-compliant 1-page PDF.



## Telegram Webhook Setup

1. Configure `PUBLIC_URL` and `ALLOWED_USER_ID` in `.env`.
2. Register the webhook with Telegram:
   ```bash
   python scripts/set_webhook.py
   ```
3. Inspect current webhook status:
   ```bash
   python scripts/set_webhook.py --info
   ```

## Commands

| Command | Action |
| :--- | :--- |
| `/start` | Overview of bot capabilities and commands |
| `/ping` | Instant connectivity check (replies `pong`) |
| `apply to <role> at <company>` or `apply in <company> for <role>` | Shows the matching saved job card with **Apply**. Nothing is applied until you tap Apply. |
| `skip <company>` | Marks one matching saved job as skipped. If several match, nothing changes. |
| `/jobs` | Find entry-level engineering roles in India, Japan, the US and the UK on 47 Greenhouse & Lever boards. Shows only roles that reach fit 60/100. Takes a few minutes. |
| `/tailor` | Prompt to tailor resume against a pasted JD or uploaded `.txt` file |
| `/digest` | Generate daily career digest (openings, skill gaps, learning nudge) |
| `/draft <project>` | Generate social media post draft grounded in master resume facts |
| `/ask <prompt>` | Query the career assistant directly |
| `/cancel` | Cancel active multi-step operation |

## How `/jobs` Chooses Roles

1. Fetch public Greenhouse and Lever boards. A failed board is reported in Telegram, not skipped silently.
2. Keep engineering titles only. "Intern" or "Associate" alone is not enough, and senior, management, level II+ and non-software engineering titles are excluded.
3. Keep India, Japan, US and UK locations. A posting with no location is labelled "location not listed".
4. Score up to 300 roles, spread across companies so one board cannot use the whole window.
5. Fit score: skill coverage from the master resume, with two caps. A JD that names fewer than 4 recognisable skills, or matches fewer than 3 of them, cannot score above 55. A JD that asks for more experience than the resume shows is capped at 50.
6. Show only roles at fit 60 or above. If none qualify, the bot says how many were scored and the best score.

The score measures skill overlap only. It does not know your target role, seniority, or interests, so read the "Missing" line on each card.

### Your Preferences (optional)

Copy `data/job_preferences.example.json` to `data/job_preferences.json` (gitignored, stays on your machine):

```json
{
  "min_fit_score": 60,
  "exclude_title_keywords": ["sales", "recruiter", "clearance"]
}
```

- `min_fit_score`: whole number 0–100. Roles below it are not shown.
- `exclude_title_keywords`: whole words. A title containing one is dropped before scoring.

An invalid file makes `/jobs` reply with the exact problem instead of ignoring it. A missing file uses the defaults above.

## Running Tests

```bash
python -m unittest discover tests
```
