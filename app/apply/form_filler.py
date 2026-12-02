"""Playwright automation for submitting approved job applications on company career portals.

Runs in GitHub Actions (not on Render's 512MB RAM instance).
Only executes for jobs explicitly approved by the user via Telegram.
Automates Greenhouse and Lever company application forms only (no LinkedIn, Naukri, or Indeed).
"""

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any

# Add project root to sys.path
project_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(project_root))

from app.resume.tailor import load_master_resume  # noqa: E402

logger = logging.getLogger(__name__)


async def fill_application_form(
    job_url: str,
    resume_pdf_path: Path,
    master_resume_path: Path | None = None,
    headless: bool = True,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Fill out an approved job application on Greenhouse or Lever.

    Args:
        job_url: Direct URL to the application page.
        resume_pdf_path: Path to the generated 1-page tailored PDF resume.
        master_resume_path: Optional custom master resume path.
        headless: Whether to run Playwright in headless mode.
        dry_run: When True, fills the form and takes a screenshot but DOES NOT click submit.

    Returns:
        Dict with status, screenshot_path, and execution details.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return {
            "success": False,
            "error": "Playwright is not installed. Run 'pip install playwright && playwright install chromium'.",
        }

    master = load_master_resume(master_resume_path)
    contact = master.get("contact", {})
    name = str(contact.get("name", "")).strip()
    name_parts = name.split(maxsplit=1)
    first_name = name_parts[0] if name_parts else "Candidate"
    last_name = name_parts[1] if len(name_parts) > 1 else ""

    email = str(contact.get("email", "")).strip()
    phone = str(contact.get("phone", "")).strip()
    linkedin = str(contact.get("linkedin", "")).strip()
    github = str(contact.get("github", "")).strip()

    screenshot_dir = Path("output/application_screenshots")
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    screenshot_path = screenshot_dir / f"application_preview.png"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await context.new_page()

        try:
            logger.info("Navigating to application URL: %s", job_url)
            await page.goto(job_url, timeout=30000, wait_until="networkidle")

            # 1. Fill First Name & Last Name (Greenhouse / Lever selectors)
            first_name_input = page.locator('input[id*="first_name"], input[name*="first_name"], input[name*="firstName"], input[id*="first-name"]')
            if await first_name_input.count() > 0:
                await first_name_input.first.fill(first_name)
            else:
                name_input = page.locator('input[id*="name"], input[name*="name"]')
                if await name_input.count() > 0:
                    await name_input.first.fill(f"{first_name} {last_name}".strip())

            last_name_input = page.locator('input[id*="last_name"], input[name*="last_name"], input[name*="lastName"], input[id*="last-name"]')
            if await last_name_input.count() > 0:
                await last_name_input.first.fill(last_name)

            # 2. Fill Email
            email_input = page.locator('input[type="email"], input[name*="email"], input[id*="email"]')
            if await email_input.count() > 0 and email:
                await email_input.first.fill(email)

            # 3. Fill Phone
            phone_input = page.locator('input[type="tel"], input[name*="phone"], input[id*="phone"]')
            if await phone_input.count() > 0 and phone:
                await phone_input.first.fill(phone)

            # 4. Fill LinkedIn / GitHub if inputs exist
            if linkedin:
                li_input = page.locator('input[name*="linkedin"], input[id*="linkedin"], input[aria-label*="LinkedIn"]')
                if await li_input.count() > 0:
                    await li_input.first.fill(linkedin)

            if github:
                gh_input = page.locator('input[name*="github"], input[id*="github"], input[aria-label*="GitHub"]')
                if await gh_input.count() > 0:
                    await gh_input.first.fill(github)

            # 5. Attach tailored resume PDF
            if resume_pdf_path.is_file():
                file_input = page.locator('input[type="file"]')
                if await file_input.count() > 0:
                    await file_input.first.set_input_files(str(resume_pdf_path.resolve()))
                    logger.info("Uploaded tailored resume: %s", resume_pdf_path)

            # 6. Capture full verification screenshot
            await page.screenshot(path=str(screenshot_path), full_page=True)
            logger.info("Captured verification screenshot to %s", screenshot_path)

            # 7. Submit only if dry_run is False
            if not dry_run:
                submit_button = page.locator('button[type="submit"], input[type="submit"]')
                if await submit_button.count() > 0:
                    await submit_button.first.click()
                    await page.wait_for_timeout(5000)
                    post_submit_path = screenshot_dir / "application_submitted.png"
                    await page.screenshot(path=str(post_submit_path), full_page=True)
                    return {
                        "success": True,
                        "submitted": True,
                        "screenshot": str(post_submit_path),
                    }

            return {
                "success": True,
                "submitted": False,
                "dry_run": dry_run,
                "screenshot": str(screenshot_path),
            }

        except Exception as exc:
            logger.error("Playwright application error: %s", type(exc).__name__)
            return {
                "success": False,
                "error": str(exc),
            }
        finally:
            await browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill out job application via Playwright.")
    parser.add_argument("job_url", help="URL of job application page")
    parser.add_argument("resume_path", help="Path to tailored PDF resume")
    parser.add_argument("--submit", action="store_true", help="Submit the form (default: dry run)")
    args = parser.parse_args()

    result = asyncio.run(
        fill_application_form(
            job_url=args.job_url,
            resume_pdf_path=Path(args.resume_path),
            dry_run=not args.submit,
        )
    )
    print("Application Result:", result)


if __name__ == "__main__":
    main()
