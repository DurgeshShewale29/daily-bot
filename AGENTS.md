# AGENTS.md

Read this file fully before every task. If a request conflicts with a rule here, stop and tell the user instead of working around the rule.

## 1. Project

A personal career assistant for a B.Tech student, controlled from Telegram.

It does five things:
1. Finds jobs matching the roles the user has set.
2. Tailors the user's resume to each job description (JD).
3. Applies to jobs, but only after the user approves.
4. Drafts and schedules social media posts.
5. Sends a daily career digest (openings, skills, news, learning nudge).

Telegram is the main interface. A small web dashboard is optional (section 7).

## 2. Strict rules (never break these)

### Honesty and safety
- **Never invent resume content.** The LLM may reword, reorder, and select from `data/master_resume.json`. It must never add skills, projects, employers, degrees, dates, or numbers that are not in that file. If a JD asks for a skill the user lacks, leave it out and flag the gap in the match report.
- **Never submit an application without explicit approval** from the user in Telegram (Apply button) for that specific job.
- **Never post to social media without approval.** Draft first, then wait for the user to confirm.
- **Never automate LinkedIn, Naukri, or Indeed** (no scraping, no bots, no form filling). Use company career pages, Greenhouse/Lever public APIs, and official APIs only. The user's accounts must not be put at risk.
- **Never commit secrets.** API keys and tokens live in environment variables. Keep `.env` in `.gitignore`. Provide `.env.example` with empty values.
- **Never log personal data** (resume contents, phone, email, application answers) to console or files that get committed.
- Respect each site's robots.txt and terms. If a source forbids automation, skip it and say so.

### Free-only constraint
- Everything must run at zero cost. No paid APIs, no paid hosting, no credit-card-required services.
- LLM: use a free tier (Gemini via Google AI Studio is the default). Wrap all LLM calls in one module (`llm.py`) so the provider can be swapped. Handle rate limits with retries and backoff. Never loop over hundreds of jobs; cap to a small daily batch (default 10).
- Before using any third-party service, check its current free-tier limits in its docs. Limits change.
- If a feature cannot be done free, say so and propose a free alternative. Do not quietly add a paid dependency.

### Code discipline
- Python 3.11+. Type hints on public functions. Small modules, one job each.
- Every scheduled job must be **idempotent**: running it twice must not double-apply, double-post, or double-send.
- Every external call (HTTP, LLM, database) has a timeout and error handling that fails with a clear message to the user in Telegram.
- No feature is finished until it has been run once end to end and the result reported honestly. If something was not tested, say so.
- Do not add dependencies without a reason. Prefer the standard library.

## 3. Hosting (free tier)

- **Render free web service** runs the Telegram bot (webhook) and the `/health` endpoint.
  - It spins down after 15 minutes without traffic. An external pinger (UptimeRobot or cron-job.org) hits `/health` every 10 minutes to keep it awake.
  - 750 free instance hours per month: run **one** free web service only.
  - 512 MB RAM: do not run Playwright or other heavy browsers here.
  - The disk is temporary. Never rely on local files for persistent data.
- **GitHub Actions** (cron) runs heavy or scheduled work, including Playwright-based form filling, then reports to Telegram.
- **Database:** a free external database (Supabase, Neon, or Turso). Not the Render free Postgres (it expires) and not a local SQLite file on Render.
- `/health` returns a plain "ok" instantly and does no real work (no LLM calls, no database reads).
- Build order: `/health` first, deploy, confirm it works, then add the bot.

## 4. Architecture

```
Telegram bot (webhook on Render)
        |
  Orchestrator (tool-calling loop, LLM via llm.py)
        |
  job_finder   resume_tailor   applier   social   digest
        |
  Free external DB + scheduler (APScheduler, GitHub Actions cron)
```

Suggested layout:

```
app/
  main.py            # web app, /health, Telegram webhook
  bot/               # handlers, buttons, message copy
  llm.py             # single LLM wrapper
  jobs/              # fetchers for Greenhouse, Lever, other public sources
  resume/            # master resume loader, tailor, PDF render
  apply/             # form filling (runs in GitHub Actions)
  social/            # drafting and scheduling
  digest/            # daily career digest
  db.py
data/
  master_resume.json # source of truth for all resume content
.agents/
  skills/            # one folder per feature, each with SKILL.md
web/                 # optional dashboard (section 7)
```

Application record (store for every job): job id, company, role, JD text, match score, resume version used, status, timestamps.

## 5. Resume tailoring rules

- Input: master resume JSON plus the JD. Output: a one-page PDF and a short match report.
- Keep facts fixed. Change only emphasis, ordering, and wording.
- Use the JD's own terms only where they truthfully describe something the user has done.
- Plain, single-column, text-selectable PDF so applicant tracking systems can read it. No tables, icons, or images for layout.
- Write bullets the way a student would: specific and modest, with real numbers only if they exist in the master file.

## 6. Writing rules (all generated text: bot messages, posts, digest, cover notes, UI copy)

These come from research on how AI-generated text reads. A large-scale study of the web found that AI-generated text is measurably more semantically similar to other AI text, and more positive in sentiment, than human text. A survey in the same paper found most people also feel online writing is becoming generic and artificially cheerful (the survey measured perception; only the similarity and positivity effects were confirmed in the web data). Write so that none of this shows.

- **Be specific.** Every sentence should contain a concrete fact, number, name, or action from the user's real data. If a sentence could appear in anyone's post or email, rewrite or cut it.
- **Don't be relentlessly positive.** Say when a job is a weak match, when a skill is missing, when a deadline is tight. No cheerleading, no "Great news!", no stacked exclamation marks.
- **No filler openers or closers.** Cut "I hope this finds you well", "In today's fast-paced world", "Let's dive in", "game-changer", "unlock", "leverage", "passionate about", "excited to announce", "thrilled".
- **No rule-of-three lists and no "It's not just X, it's Y" constructions** unless the content truly has three parts.
- **Vary sentence length.** Short and long sentences mixed. Avoid every bullet having the same shape.
- **Use the user's voice.** Keep `data/voice_samples.md` (a few things the user actually wrote). Match its vocabulary and rhythm. Ask the user for samples if the file is empty.
- **Include sources.** Digest items and any factual claim link to the original page. Do not state facts without a source.
- **Shorter is better.** Do not pad. If the point takes two sentences, use two.
- **Say what you don't know.** Uncertain or unverified information is labeled as such.

## 7. UI rules (web dashboard, resume PDF, Telegram layout)

The bar: a person should not be able to tell a machine built it. The UNC Hussman eye-tracking study comparing a human-designed site with an AI-generated one found the AI site was visually appealing but fell short on user experience: navigation felt clunky and information was not presented intuitively. So look is not enough. **Usability comes first, then distinctive visual identity.**

Before writing any UI code, read `.agents/skills/frontend-design/SKILL.md` if it exists. Then follow this section.

### Process
1. **Plan first.** Write a short design plan before coding: 4 to 6 named hex colors, the typefaces and their roles, a layout concept (one sentence plus an ASCII wireframe), and what makes this design specific to this product.
2. **Test the plan for genericness.** If any part looks like what you would produce for any dashboard, change it and note what you changed.
3. **Build.** Then look at a screenshot at desktop and phone widths and fix what is weak before calling it done.
4. **Remove one thing.** Cut one decorative element before finishing.

### Usability (this matters most)
- Design around the user's real task: see today's matched jobs, approve or skip, check application status, review posts. The first screen answers "what needs my attention today?"
- Navigation must be obvious in under five seconds. Use plain labels that describe what the user finds there ("Jobs", "Applications", "Drafts"), not clever names.
- Show information in the order the user needs it to decide. For a job: role, company, match score, what is missing, then the Apply/Skip actions.
- Keep the same action names across the whole flow. A button that says "Apply" results in a confirmation that says "Applied".
- Errors say what happened and what to do next. Empty states tell the user what to do. No apologies, no vague messages.
- Mobile first. The user will often look at this on a phone.
- Accessibility floor: readable contrast, visible keyboard focus, real `<button>` and `<a>` elements, labels on inputs, `prefers-reduced-motion` respected.

### Visual identity
- Make deliberate choices specific to this product (a student's career tool), not defaults.
- Pick one or two typefaces on purpose, set a clear type scale, keep body lines under about 80 characters. Do not default to the same sans-serif every generated site uses.
- Spend boldness in **one** place. Let one element be memorable and keep everything else quiet.
- Vary hierarchy. Not every element is a card, not every card has the same radius and shadow.

### Common AI tells: do not use unless the user asks for them
- Cream background with a serif headline and a terracotta/clay accent.
- Near-black background with a single neon green or orange-red accent.
- Purple-to-blue gradient washes, glowing blobs, glassmorphism.
- A grid of identical rounded cards with the same soft grey shadow.
- Small tracked-out ALL-CAPS label above every heading ("eyebrow" labels).
- Numbered markers (01 / 02 / 03) on content that is not a real sequence.
- One word in a headline highlighted in a different color or italic.
- Labels like "WORD — fragment", middle-dot meta strings ("A · B · C"), and arrows (→) appended to every link.
- Monospace font for every small label.
- Fade-and-slide-up animation on every section and hover lift on every card.
- Emoji as icons, generic stock-style hero illustrations, "Welcome back!" greetings.
- Hero sections with a big number, small caption, and gradient accent when there is no real statistic to show.
- Placeholder copy such as "Streamline your workflow" or "Supercharge your career".
- Mismatched or default icon sets used at random sizes.

### Motion
- Only motion that answers a user action (expanding, confirming, saving) or one deliberate page-load moment. Nothing else.

### Content
- Use real data from the database in every screen and demo. No lorem ipsum, no fake companies named "Acme".
- Use sentence case. Plain verbs. One job per piece of text.

### Resume PDF and Telegram messages
- The resume is a document, not a design showpiece: clean typographic hierarchy, generous but consistent spacing, one typeface family, ATS-readable.
- Telegram messages: lead with the decision the user must make, keep it short, put the JD link and match score up front, use buttons for Apply and Skip.

## 8. How to work

1. Restate the task in one or two lines, and list any assumptions.
2. Check this file and the relevant skill in `.agents/skills/`.
3. Make a short plan for anything larger than a small edit, and wait for approval on risky steps (anything that applies, posts, or sends).
4. Build in small steps. Run it. Fix it.
5. Report what works, what was not tested, and what limits (free-tier, rate, memory) might affect it.
6. Update this file or the relevant skill when a new rule is learned.

When unsure whether something costs money, risks the user's accounts, or could put false information in their name: stop and ask.


   - Never read, print, copy, or transmit the contents of .env or any file holding secrets. Use .env.example for variable names. If a task needs a secret value checked, ask the user to check it.