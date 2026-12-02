"""Telegram webhook and polling update processing and command handlers."""

import asyncio
from dataclasses import asdict
from datetime import datetime
import logging
from pathlib import Path
import time
from typing import Any

import httpx

from app.config import get_settings
from app.bot.intents import JobCommand, match_jobs, parse_job_command
from app.db import (
    get_job,
    get_recent_jobs,
    get_social_draft,
    save_social_draft,
    save_tailored_resume,
    update_job_status,
    update_social_draft_status,
)
from app.digest import generate_daily_digest
from app.jobs import discover_and_screen_jobs
from app.jobs.fetcher import DiscoveryStats
from app.jobs.fit import MIN_FIT_SCORE
from app.jobs.preferences import load_preferences
from app.llm import generate
from app.resume.render import render_tailored_pdf
from app.resume.tailor import tailor_resume, validate_jd_text
from app.social import draft_project_post

logger = logging.getLogger(__name__)

MIN_JD_WORDS = 40
MIN_JD_CHARS = 250
STATE_TIMEOUT_SECONDS = 600  # 10 minutes

START_MESSAGE = (
    "Career assistant for B.Tech student workflows.\n\n"
    "Functions:\n"
    "1. Finds jobs matching configured roles.\n"
    "2. Tailors master resume to job descriptions without inventing facts.\n"
    "3. Prepares job applications for your explicit approval before submission.\n"
    "4. Drafts social media posts for your confirmation.\n"
    "5. Sends a daily career digest with openings and learning updates.\n\n"
    "Commands:\n"
    "/ping - Connectivity check (replies pong)\n"
    "/jobs - Screen matching engineering roles from Greenhouse & Lever\n"
    "/tailor - Tailor resume to a job description (PDF output)\n"
    "/digest - Daily career digest (openings, skills, learning nudge)\n"
    "/draft <project> - Draft social media post grounded in master resume\n"
    "/ask <prompt> - Query the career assistant\n"
    "/cancel - Cancel the active operation\n"
    "/start - Show this overview"
)

# User conversation state tracking for multi-step commands (e.g. /tailor)
_user_states: dict[str, dict[str, Any]] = {}


def redact_secrets(text: str) -> str:
    """Scrub sensitive bot tokens and API keys from error messages or logs."""
    if not text:
        return ""
    settings = get_settings()
    secrets = [
        settings.telegram_bot_token,
        settings.gemini_api_key,
        settings.groq_api_key,
        settings.telegram_webhook_secret,
    ]
    for secret in secrets:
        if secret and len(secret) > 4:
            text = text.replace(secret, "[REDACTED]")
    return text


async def _send_job_card(chat_id: int | str, index: int, job: dict[str, Any]) -> None:
    """Send one job card with Apply and Skip buttons. Used by /jobs and typed commands."""
    score = job.get("match_score")
    score_str = f"{score}/100" if score is not None else "Unscored"
    matched = job.get("matched_skills") or []
    missing = job.get("missing_skills") or []
    matched_str = ", ".join(matched[:4]) if matched else "None"
    missing_str = ", ".join(missing[:3]) if missing else "None"
    location = job.get("location")
    loc_str = f" ({location})" if location else " (location not listed)"

    card = (
        f"{index}. {job.get('role')} — {job.get('company')}{loc_str}\n"
        f"   Score: {score_str}\n"
        f"   Matched: {matched_str}\n"
        f"   Missing: {missing_str}\n"
        f"   Link: {job.get('url')}"
    )
    reply_markup = {
        "inline_keyboard": [
            [
                {"text": "✅ Apply", "callback_data": f"apply:{job['id']}"},
                {"text": "⏭️ Skip", "callback_data": f"skip:{job['id']}"},
            ]
        ]
    }
    await send_telegram_message(chat_id=chat_id, text=card, reply_markup=reply_markup)


async def _handle_job_command(chat_id: int | str, command: JobCommand) -> tuple[bool, str]:
    """Handle "apply to ..." and "skip ...". Never approves, tailors or submits on its own.

    apply: shows the matching job card(s). The user taps Apply to approve.
    skip: marks a single clear match as skipped. Ambiguous matches change nothing.
    """
    matches = match_jobs(get_recent_jobs(limit=500), command.company, command.role)

    if not matches:
        await send_telegram_message(
            chat_id=chat_id,
            text=(
                f"No saved role matches {command.describe()}. "
                "Run /jobs to search first, then try again with the company and role as shown on the card."
            ),
        )
        return True, f"{command.action} (no match)"

    if command.action == "skip":
        if len(matches) > 1:
            names = "; ".join(f"{j['role']} at {j['company']}" for j in matches[:5])
            await send_telegram_message(
                chat_id=chat_id,
                text=f"{len(matches)} saved roles match {command.describe()}: {names}. "
                "Nothing was skipped. Name the role too, or tap Skip on the card.",
            )
            return True, "skip (ambiguous)"
        job = matches[0]
        update_job_status(job["id"], "skipped")
        await send_telegram_message(
            chat_id=chat_id, text=f"Skipped {job['role']} at {job['company']}."
        )
        return True, "skip"

    if len(matches) > 1:
        shown = matches[:3]
        await send_telegram_message(
            chat_id=chat_id,
            text=(
                f"{len(matches)} saved roles match {command.describe()}. Showing {len(shown)}. "
                "Tap Apply on the one you want. Nothing is applied or submitted without your tap."
            ),
        )
        for i, job in enumerate(shown, start=1):
            await _send_job_card(chat_id, i, job)
        return True, "apply (choose)"

    job = matches[0]
    await send_telegram_message(
        chat_id=chat_id,
        text="Found it. Tap Apply to approve this role, or Skip. Nothing is applied or submitted without your tap.",
    )
    await _send_job_card(chat_id, 1, job)
    return True, "apply (card)"


def _format_empty_result(stats: DiscoveryStats, min_fit: int = MIN_FIT_SCORE) -> str:
    """Explain why /jobs returned nothing, using the run's real counts."""
    if stats.candidates == 0:
        return (
            f"Fetched {stats.fetched} postings, but none were new engineering roles "
            "in India, Japan, the US or the UK that are not already saved."
        )
    if stats.scored == 0:
        return (
            f"Checked {stats.candidates} new roles, but none had enough recognisable "
            "skills in the job description to score."
        )
    best = f"{stats.best_score}/100" if stats.best_score is not None else "none"
    return (
        f"Scored {stats.scored} new roles. None reached the fit bar of {min_fit}/100 "
        f"(best was {best}), so none are shown. This is a result, not an error."
    )


def _format_failed_boards(failed: list[str]) -> str:
    """Tell the user which job boards did not respond. Empty string if all did."""
    if not failed:
        return ""
    shown = "; ".join(failed[:8])
    more = f" (and {len(failed) - 8} more)" if len(failed) > 8 else ""
    return (
        f"{len(failed)} board(s) could not be fetched, so their jobs are missing "
        f"from this list: {shown}{more}. Run /jobs again later to retry."
    )


def is_valid_jd_length(text: str) -> bool:
    """Check if JD meets the minimum length requirement (>= 40 words and >= 250 chars)."""
    trimmed = text.strip()
    words = trimmed.split()
    return len(words) >= MIN_JD_WORDS and len(trimmed) >= MIN_JD_CHARS


def is_long_plain_message(text: str) -> bool:
    """Check if plain text message is long enough to look like an unprompted JD."""
    trimmed = text.strip()
    words = trimmed.split()
    return len(words) >= MIN_JD_WORDS or len(trimmed) >= MIN_JD_CHARS


async def send_telegram_message(
    chat_id: int | str,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    """Send text message to Telegram chat with timeout and error handling."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        logger.error("Cannot send Telegram message: TELEGRAM_BOT_TOKEN is not set")
        return False

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.error("Failed to send Telegram message to chat: %s", type(exc).__name__)
        return False


async def answer_telegram_callback(callback_query_id: str, text: str = "") -> bool:
    """Acknowledge Telegram callback query to dismiss loading state."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        return False

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/answerCallbackQuery"
    payload = {"callback_query_id": callback_query_id, "text": text}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            return True
    except httpx.HTTPError as exc:
        logger.error("Failed to answer callback query: %s", type(exc).__name__)
        return False


async def send_telegram_document(
    chat_id: int | str,
    file_path: Path,
    caption: str = "",
) -> bool:
    """Send a document (PDF) to Telegram chat with timeout and error handling."""
    settings = get_settings()
    if not settings.telegram_bot_token:
        logger.error("Cannot send Telegram document: TELEGRAM_BOT_TOKEN is not set")
        return False

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendDocument"
    data = {"chat_id": chat_id, "caption": caption}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            with open(file_path, "rb") as f:
                files = {"document": (file_path.name, f, "application/pdf")}
                resp = await client.post(url, data=data, files=files)
                resp.raise_for_status()
                return True
    except httpx.HTTPError as exc:
        logger.error("Failed to send Telegram document: %s", type(exc).__name__)
        return False


async def download_telegram_document(file_id: str) -> str:
    """Download text document uploaded by user and decode as UTF-8."""
    settings = get_settings()
    base = f"https://api.telegram.org/bot{settings.telegram_bot_token}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        info_resp = await client.get(f"{base}/getFile?file_id={file_id}")
        info_resp.raise_for_status()
        file_path = info_resp.json()["result"]["file_path"]

        file_url = f"https://api.telegram.org/file/bot{settings.telegram_bot_token}/{file_path}"
        file_resp = await client.get(file_url)
        file_resp.raise_for_status()
        return file_resp.content.decode("utf-8", errors="replace")


async def _process_tailor_jd(chat_id: int | str, jd_text: str) -> tuple[bool, str]:
    """Execute resume tailoring, PDF generation, DB record saving, and Telegram delivery."""
    await send_telegram_message(
        chat_id=chat_id,
        text="Analyzing job description and tailoring resume...",
    )

    try:
        # 1. Tailor and validate content
        tailored_result = await asyncio.to_thread(tailor_resume, jd_text)
        report = tailored_result.match_report
        content = tailored_result.tailored_content
        warnings = tailored_result.warnings

        # 2. Render 1-page PDF
        timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        pdf_filename = f"tailored_resume_{timestamp_str}.pdf"
        output_dir = Path("data/tailored_resumes")
        output_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = output_dir / pdf_filename

        await asyncio.to_thread(render_tailored_pdf, content, pdf_path)

        # 3. Save record to local database
        await asyncio.to_thread(
            save_tailored_resume,
            jd_text=jd_text,
            match_score=report.score,
            matched_skills=report.matched_skills,
            missing_skills=report.missing_skills,
            reasoning=report.reasoning,
            pdf_path=str(pdf_path),
            warnings=warnings,
            risks=report.risks,
        )

        # 4. Reply with match report first (short, honest, plain)
        report_lines = [
            f"Match Report: {report.score}/100",
            "",
            f"Reasoning: {report.reasoning}",
        ]
        if report.risks:
            report_lines.extend(["", f"Risks: {report.risks}"])
        report_lines.extend([
            "",
            f"Matched Skills: {', '.join(report.matched_skills) if report.matched_skills else 'None'}",
            f"Missing Skills: {', '.join(report.missing_skills) if report.missing_skills else 'None'}",
        ])
        if warnings:
            report_lines.append("")
            report_lines.append(f"Verification Warnings ({len(warnings)}):")
            for w in warnings[:3]:
                report_lines.append(f"- {w}")
            if len(warnings) > 3:
                report_lines.append(f"- ...and {len(warnings) - 3} more")

        await send_telegram_message(chat_id=chat_id, text="\n".join(report_lines))

        # 5. Send PDF
        await send_telegram_document(
            chat_id=chat_id,
            file_path=pdf_path,
            caption=f"Tailored Resume (Score: {report.score}/100)",
        )
        return True, "/tailor (success)"

    except Exception as exc:
        logger.error("Tailoring error: %s", type(exc).__name__)
        safe_msg = redact_secrets(str(exc))
        await send_telegram_message(
            chat_id=chat_id,
            text=f"Failed to tailor resume: {safe_msg}",
        )
        return True, "/tailor (error)"


async def handle_telegram_message(message: dict[str, Any]) -> tuple[bool, str]:
    """Shared handler for processing a single Telegram message.

    Validates sender against ALLOWED_USER_ID and executes supported commands.
    Used by both webhook and polling modes.
    """
    from_user = message.get("from") or {}
    sender_id = from_user.get("id")
    if sender_id is None:
        return False, "missing_sender"

    settings = get_settings()
    if not settings.allowed_user_id or str(sender_id) != settings.allowed_user_id:
        return False, "unauthorized"

    chat_id = message.get("chat", {}).get("id", sender_id)
    user_key = str(sender_id)

    raw_text = (message.get("text") or "").strip()
    document = message.get("document")

    # 1. State expiry check: expire after 10 minutes (600 seconds)
    now = time.time()
    if user_key in _user_states:
        created_at = _user_states[user_key].get("timestamp", 0)
        if now - created_at > STATE_TIMEOUT_SECONDS:
            _user_states.pop(user_key, None)

    # 2. Clear "waiting for JD" state when any command arrives and handle command
    if raw_text.startswith("/"):
        _user_states.pop(user_key, None)
        cmd = raw_text.split()[0].split("@")[0].lower()

        if cmd == "/cancel":
            await send_telegram_message(chat_id=chat_id, text="Cancelled.")
            return True, "/cancel"
        elif cmd == "/start":
            await send_telegram_message(chat_id=chat_id, text=START_MESSAGE)
            return True, "/start"
        elif cmd == "/ping":
            await send_telegram_message(chat_id=chat_id, text="pong")
            return True, "/ping"
        elif cmd == "/ask":
            parts = raw_text.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                await send_telegram_message(
                    chat_id=chat_id,
                    text="Usage: /ask <your question>",
                )
                return True, "/ask (empty)"

            user_prompt = parts[1].strip()
            try:
                answer = await asyncio.to_thread(generate, user_prompt)
                if len(answer) > 4000:
                    answer = answer[:3990] + "\n... [truncated]"
                await send_telegram_message(chat_id=chat_id, text=answer)
                return True, "/ask"
            except Exception as exc:
                logger.error("LLM generation error: %s", type(exc).__name__)
                safe_err = redact_secrets(str(exc))
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Error generating response: {safe_err}",
                )
                return True, "/ask (error)"
        elif cmd == "/jobs":
            await send_telegram_message(
                chat_id=chat_id,
                text=(
                    "Scanning Greenhouse and Lever boards for entry-level engineering "
                    "roles in India, Japan, the US and the UK. This can take a few minutes."
                ),
            )
            try:
                failed_boards: list[str] = []
                stats = DiscoveryStats()
                min_fit = load_preferences().min_fit_score
                top_jobs = await discover_and_screen_jobs(
                    limit=10, failed_boards=failed_boards, stats=stats
                )
                failed_note = _format_failed_boards(failed_boards)
                if not top_jobs:
                    empty_text = _format_empty_result(stats, min_fit)
                    if failed_note:
                        empty_text += f"\n\n{failed_note}"
                    await send_telegram_message(chat_id=chat_id, text=empty_text)
                    return True, "/jobs (empty)"

                await send_telegram_message(
                    chat_id=chat_id,
                    text=(
                        f"Found {len(top_jobs)} roles at fit {min_fit}+ out of "
                        f"{stats.scored} scored. Approve with Apply to tailor resume, or Skip:"
                    ),
                )
                for i, j in enumerate(top_jobs, start=1):
                    await _send_job_card(chat_id, i, asdict(j))

                if failed_note:
                    await send_telegram_message(chat_id=chat_id, text=failed_note)

                return True, "/jobs (success)"

            except Exception as exc:
                logger.error("Job discovery error: %s", type(exc).__name__)
                safe_err = redact_secrets(str(exc))
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Failed to fetch jobs: {safe_err}",
                )
                return True, "/jobs (error)"
        elif cmd == "/digest":
            await send_telegram_message(
                chat_id=chat_id,
                text="Preparing your daily career digest...",
            )
            try:
                digest_text = await asyncio.to_thread(generate_daily_digest)
                await send_telegram_message(chat_id=chat_id, text=digest_text)
                return True, "/digest (success)"
            except Exception as exc:
                logger.error("Digest generation error: %s", type(exc).__name__)
                safe_err = redact_secrets(str(exc))
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Failed to generate digest: {safe_err}",
                )
                return True, "/digest (error)"
        elif cmd == "/draft":
            parts = raw_text.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                await send_telegram_message(
                    chat_id=chat_id,
                    text="Usage: /draft <project_name>\nExample: /draft Spark AI",
                )
                return True, "/draft (empty)"

            p_name = parts[1].strip()
            await send_telegram_message(
                chat_id=chat_id,
                text=f"Drafting technical post for project '{p_name}'...",
            )
            try:
                post_text = await asyncio.to_thread(draft_project_post, p_name)
                draft_id = save_social_draft(p_name, post_text)
                reply_markup = {
                    "inline_keyboard": [
                        [
                            {"text": "✅ Approve Draft", "callback_data": f"draft_approve:{draft_id}"},
                            {"text": "❌ Discard", "callback_data": f"draft_discard:{draft_id}"},
                        ]
                    ]
                }
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Technical Post Draft ({p_name}):\n\n{post_text}",
                    reply_markup=reply_markup,
                )
                return True, "/draft (success)"
            except Exception as exc:
                logger.error("Social drafting error: %s", type(exc).__name__)
                safe_err = redact_secrets(str(exc))
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Failed to draft post: {safe_err}",
                )
                return True, "/draft (error)"
        elif cmd == "/tailor":
            parts = raw_text.split(maxsplit=1)
            inline_text = parts[1].strip() if len(parts) > 1 else ""
            if inline_text:
                if not is_valid_jd_length(inline_text):
                    _user_states[user_key] = {
                        "state": "waiting_for_jd",
                        "timestamp": time.time(),
                    }
                    await send_telegram_message(
                        chat_id=chat_id,
                        text="Send the job description as your next message, or upload it as a .txt file.",
                    )
                    return True, "/tailor (prompted)"

                is_valid, error_msg, signals, skills = validate_jd_text(inline_text)
                if not is_valid:
                    _user_states[user_key] = {
                        "state": "waiting_for_jd",
                        "timestamp": time.time(),
                    }
                    await send_telegram_message(
                        chat_id=chat_id,
                        text=error_msg,
                    )
                    return True, "/tailor (not a jd)"

                return await _process_tailor_jd(chat_id=chat_id, jd_text=inline_text)

            # If it is too short or missing, ignore it and ask for the JD
            _user_states[user_key] = {
                "state": "waiting_for_jd",
                "timestamp": time.time(),
            }
            await send_telegram_message(
                chat_id=chat_id,
                text="Send the job description as your next message, or upload it as a .txt file.",
            )
            return True, "/tailor (prompted)"
        else:
            await send_telegram_message(
                chat_id=chat_id,
                text="Unrecognized command. Available commands: /start, /ping, /jobs, /tailor, /digest, /draft, /ask, /cancel",
            )
            return True, "unrecognized"

    # 3. Active "waiting for JD" state processing
    if user_key in _user_states and _user_states[user_key].get("state") == "waiting_for_jd":
        jd_text = ""
        if document:
            doc_name = str(document.get("file_name") or "")
            file_size = document.get("file_size") or 0
            if not doc_name.lower().endswith(".txt"):
                await send_telegram_message(
                    chat_id=chat_id,
                    text="Please upload the job description as a plain .txt file.",
                )
                return True, "/tailor (invalid file type)"
            if file_size > 100 * 1024:
                await send_telegram_message(
                    chat_id=chat_id,
                    text="File is too large. Please upload a .txt file under 100 KB.",
                )
                return True, "/tailor (file too large)"

            file_id = document.get("file_id", "")
            try:
                jd_text = await download_telegram_document(file_id)
            except Exception as exc:
                logger.error("Download error: %s", type(exc).__name__)
                await send_telegram_message(
                    chat_id=chat_id,
                    text=f"Failed to read attached file '{doc_name}'. Please ensure it is a valid UTF-8 text file.",
                )
                return True, "/tailor (doc download error)"
        else:
            jd_text = raw_text

        # Reject job descriptions that are too short (minimum 40 words and 250 characters after trimming)
        if not is_valid_jd_length(jd_text):
            await send_telegram_message(
                chat_id=chat_id,
                text="That looks too short to be a job description. Paste the full JD or upload it as a .txt file.",
            )
            # Update timestamp and keep waiting for a proper JD
            _user_states[user_key]["timestamp"] = time.time()
            return True, "/tailor (too short)"

        # Reject text that is not a valid job description (missing signals or skills)
        is_valid, error_msg, signals, skills = validate_jd_text(jd_text)
        if not is_valid:
            await send_telegram_message(
                chat_id=chat_id,
                text=error_msg,
            )
            # Do not call LLM, do not make PDF, do not save record, keep waiting for JD
            _user_states[user_key]["timestamp"] = time.time()
            return True, "/tailor (not a jd)"

        # Valid JD length and signals: clear waiting state and tailor resume
        _user_states.pop(user_key, None)
        return await _process_tailor_jd(chat_id=chat_id, jd_text=jd_text)

    # 4. If a .txt file or long plain message arrives while no /tailor is pending, reject with guidance
    if document:
        await send_telegram_message(
            chat_id=chat_id,
            text="Send /tailor first, then the job description.",
        )
        return True, "unprompted_file"

    if not raw_text:
        return False, "non_text"

    # Typed job commands. Short messages only, so a pasted JD is never read as a command.
    if not is_long_plain_message(raw_text):
        command = parse_job_command(raw_text)
        if command:
            return await _handle_job_command(chat_id, command)

    if is_long_plain_message(raw_text):
        await send_telegram_message(
            chat_id=chat_id,
            text="Send /tailor first, then the job description.",
        )
        return True, "unprompted_jd"

    await send_telegram_message(
        chat_id=chat_id,
        text="Unrecognized command. Available commands: /start, /ping, /jobs, /tailor, /digest, /draft, /ask, /cancel",
    )
    return True, "unrecognized"


async def handle_telegram_callback(callback_query: dict[str, Any]) -> tuple[bool, str]:
    """Process Telegram inline button callbacks (Apply / Skip approval)."""
    cq_id = callback_query.get("id", "")
    from_user = callback_query.get("from") or {}
    sender_id = from_user.get("id")

    settings = get_settings()
    if not settings.allowed_user_id or str(sender_id) != settings.allowed_user_id:
        await answer_telegram_callback(cq_id, text="Unauthorized.")
        return False, "unauthorized"

    data = callback_query.get("data", "")
    message = callback_query.get("message") or {}
    chat_id = message.get("chat", {}).get("id", sender_id)

    if data.startswith("apply:"):
        job_id = data.split("apply:", 1)[1]
        await answer_telegram_callback(cq_id, text="Application approved!")
        job = get_job(job_id)
        if not job:
            await send_telegram_message(chat_id=chat_id, text=f"Job record not found: {job_id}")
            return True, "apply (not found)"

        update_job_status(job_id, "approved")
        await send_telegram_message(
            chat_id=chat_id,
            text=f"Approved application for {job['role']} at {job['company']}.\nGenerating tailored resume...",
        )
        # Tailor resume for this specific job JD
        await _process_tailor_jd(chat_id=chat_id, jd_text=job["jd_text"])
        return True, "apply (approved)"

    elif data.startswith("skip:"):
        job_id = data.split("skip:", 1)[1]
        await answer_telegram_callback(cq_id, text="Job skipped.")
        job = get_job(job_id)
        if job:
            update_job_status(job_id, "skipped")
            await send_telegram_message(
                chat_id=chat_id,
                text=f"Skipped {job['role']} at {job['company']}.",
            )
        else:
            update_job_status(job_id, "skipped")
        return True, "skip"

    elif data.startswith("draft_approve:"):
        draft_id_str = data.split("draft_approve:", 1)[1]
        try:
            draft_id = int(draft_id_str)
            update_social_draft_status(draft_id, "approved")
            await answer_telegram_callback(cq_id, text="Post draft approved!")
            await send_telegram_message(
                chat_id=chat_id,
                text="Social media post approved and scheduled for review.",
            )
            return True, "draft (approved)"
        except ValueError:
            await answer_telegram_callback(cq_id, text="Invalid draft ID.")
            return False, "draft_approve (invalid id)"

    elif data.startswith("draft_discard:"):
        draft_id_str = data.split("draft_discard:", 1)[1]
        try:
            draft_id = int(draft_id_str)
            update_social_draft_status(draft_id, "discarded")
            await answer_telegram_callback(cq_id, text="Draft discarded.")
            await send_telegram_message(
                chat_id=chat_id,
                text="Post draft discarded.",
            )
            return True, "draft (discarded)"
        except ValueError:
            await answer_telegram_callback(cq_id, text="Invalid draft ID.")
            return False, "draft_discard (invalid id)"

    await answer_telegram_callback(cq_id)
    return False, "unknown_callback"


async def handle_telegram_update(update: dict[str, Any]) -> None:
    """Handle incoming Telegram webhook or polling update."""
    message = update.get("message")
    callback_query = update.get("callback_query")
    if message:
        await handle_telegram_message(message)
    elif callback_query:
        await handle_telegram_callback(callback_query)
