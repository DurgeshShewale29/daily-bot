"""CLI script to test resume tailoring and PDF generation directly from a JD text file."""

import argparse
import sys
from pathlib import Path

# Add project root to sys.path
project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

from app.db import save_tailored_resume  # noqa: E402
from app.resume.render import render_tailored_pdf  # noqa: E402
from app.resume.tailor import tailor_resume  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tailor resume against a job description text file and render 1-page PDF."
    )
    parser.add_argument(
        "jd_path",
        nargs="?",
        default="data/sample_jd.txt",
        help="Path to job description text file (default: data/sample_jd.txt)",
    )
    parser.add_argument(
        "--output",
        default="output/test_resume.pdf",
        help="Path to output PDF file (default: output/test_resume.pdf)",
    )
    args = parser.parse_args()

    jd_file = Path(args.jd_path)
    if not jd_file.is_file():
        print(f"Error: Job description file not found: {jd_file}", file=sys.stderr)
        sys.exit(1)

    print(f"Loading job description from: {jd_file}")
    jd_text = jd_file.read_text(encoding="utf-8").strip()

    if not jd_text:
        print("Error: Job description file is empty.", file=sys.stderr)
        sys.exit(1)

    print("Running resume tailor with anti-hallucination verification...")
    result = tailor_resume(jd_text)
    report = result.match_report

    out_path = Path(args.output)
    print(f"Rendering single-page PDF to: {out_path}...")
    render_tailored_pdf(result.tailored_content, out_path)

    # Save to local database
    save_tailored_resume(
        jd_text=jd_text,
        match_score=report.score,
        matched_skills=report.matched_skills,
        missing_skills=report.missing_skills,
        reasoning=report.reasoning,
        pdf_path=str(out_path),
        warnings=result.warnings,
        risks=report.risks,
    )

    print("\n" + "=" * 50)
    print("RESUME MATCH REPORT")
    print("=" * 50)
    print(f"Score: {report.score}/100")
    print(f"Reasoning: {report.reasoning}")
    if report.risks:
        print(f"Risks: {report.risks}")
    print()
    print(f"Matched Skills ({len(report.matched_skills)}):")
    if report.matched_skills:
        print("  " + ", ".join(report.matched_skills))
    else:
        print("  None")

    print(f"\nMissing Skills ({len(report.missing_skills)}):")
    if report.missing_skills:
        print("  " + ", ".join(report.missing_skills))
    else:
        print("  None")

    print(f"\nValidation Warnings ({len(result.warnings)}):")
    if result.warnings:
        for w in result.warnings:
            print(f"  - {w}")
    else:
        print("  None (all content verified against master resume)")

    print("=" * 50)
    print(f"Generated PDF: {out_path.resolve()} ({out_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
