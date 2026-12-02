"""PDF rendering engine generating ATS-compliant, single-page resumes."""

from pathlib import Path
from typing import Any

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


class SinglePageCanvas(canvas.Canvas):
    """Canvas that tracks page count to ensure one-page constraint."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.page_count = 0

    def showPage(self) -> None:
        self.page_count += 1
        super().showPage()


def build_resume_story(
    content: dict[str, Any], scale: float = 1.0, avail_width: float = 547.2
) -> list[Any]:
    """Construct flowables for resume layout using a scalable typography scale."""
    story = []

    # Typography & sizing scaled for 1-page budget
    name_size = 15.0 * scale
    section_size = 9.5 * scale
    subhead_size = 8.5 * scale
    body_size = 8.0 * scale
    body_leading = 10.2 * scale
    spacer_large = 6.0 * scale
    spacer_small = 2.5 * scale

    primary_color = HexColor("#111827")
    muted_color = HexColor("#4B5563")
    rule_color = HexColor("#9CA3AF")

    # Styles using single font family (Helvetica)
    name_style = ParagraphStyle(
        "ResumeName",
        fontName="Helvetica-Bold",
        fontSize=name_size,
        leading=name_size + 2,
        alignment=1,  # Center
        textColor=primary_color,
        spaceAfter=spacer_small,
    )

    contact_style = ParagraphStyle(
        "ResumeContact",
        fontName="Helvetica",
        fontSize=subhead_size,
        leading=subhead_size + 3,
        alignment=1,  # Center
        textColor=muted_color,
        spaceAfter=spacer_large,
    )

    section_style = ParagraphStyle(
        "ResumeSection",
        fontName="Helvetica-Bold",
        fontSize=section_size,
        leading=section_size + 2,
        textColor=primary_color,
        spaceBefore=spacer_large,
        spaceAfter=2,
    )

    entry_title_style = ParagraphStyle(
        "EntryTitle",
        fontName="Helvetica-Bold",
        fontSize=subhead_size,
        leading=subhead_size + 2,
        textColor=primary_color,
        spaceAfter=1,
    )

    body_style = ParagraphStyle(
        "EntryBody",
        fontName="Helvetica",
        fontSize=body_size,
        leading=body_leading,
        textColor=primary_color,
    )

    right_align_style = ParagraphStyle(
        "RightAlignDate",
        fontName="Helvetica",
        fontSize=body_size,
        leading=body_leading,
        alignment=2,  # Right-aligned
        textColor=muted_color,
    )

    bullet_style = ParagraphStyle(
        "EntryBullet",
        fontName="Helvetica",
        fontSize=body_size,
        leading=body_leading,
        leftIndent=12,
        firstLineIndent=-8,
        spaceAfter=1.5,
        textColor=primary_color,
    )

    # 1. Header (Contact Info) - Skip any empty field
    contact = content.get("contact", {})
    name = contact.get("name", "Candidate")
    story.append(Paragraph(name, name_style))

    contact_parts = []
    for k in ["email", "phone", "location", "linkedin", "github", "portfolio"]:
        val = str(contact.get(k) or "").strip()
        if val:
            cleaned = val.replace("https://", "").replace("http://", "").rstrip("/")
            contact_parts.append(cleaned)

    if contact_parts:
        contact_line = " &nbsp;|&nbsp; ".join(contact_parts)
        story.append(Paragraph(contact_line, contact_style))
    story.append(HRFlowable(width="100%", thickness=0.8, color=rule_color, spaceAfter=spacer_small))

    # 2. Education - Degree, Institution, Grade exactly as stored, Dates right-aligned
    edu_list = content.get("education", [])
    if edu_list:
        story.append(Paragraph("EDUCATION", section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=rule_color, spaceAfter=spacer_small))
        for edu in edu_list:
            inst = str(edu.get("institution") or "").strip()
            deg = str(edu.get("degree") or "").strip()
            field = str(edu.get("field_of_study") or "").strip()
            start_date = str(edu.get("start_date") or "").strip()
            end_date = str(edu.get("end_date") or "").strip()
            grade = str(edu.get("gpa") or "").strip()

            dates = f"{start_date} – {end_date}".strip(" –")

            deg_str = f"<b>{deg}</b> in {field}" if (deg and field) else (f"<b>{deg}</b>" if deg else field)
            left_components = []
            if deg_str:
                left_components.append(deg_str)
            if inst:
                left_components.append(inst)
            if grade:
                # Show grade exactly as stored without adding 'GPA:' or nested parentheses
                left_components.append(grade)

            left_line = ", ".join(left_components) if len(left_components) <= 2 else f"{left_components[0]}, {left_components[1]} &nbsp;|&nbsp; {left_components[2]}"
            right_line = f"<font color='#6B7280'>{dates}</font>" if dates else ""

            date_col_w = 120.0 * scale
            left_col_w = avail_width - date_col_w
            edu_table = Table(
                [[Paragraph(left_line, body_style), Paragraph(right_line, right_align_style)]],
                colWidths=[left_col_w, date_col_w],
                hAlign="LEFT",
            )
            edu_table.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 0),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                        ("TOPPADDING", (0, 0), (-1, -1), 0),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * scale),
                    ]
                )
            )
            story.append(edu_table)
        story.append(Spacer(1, spacer_small))

    # 3. Technical Skills
    skills_dict = content.get("skills", {})
    if skills_dict:
        story.append(Paragraph("TECHNICAL SKILLS", section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=rule_color, spaceAfter=spacer_small))
        category_labels = {
            "languages": "Languages",
            "frameworks_and_frontend": "Frameworks And Frontend",
            "frameworks": "Frameworks",
            "databases": "Databases",
            "ai_and_llm": "AI & LLM",
            "tools_and_infrastructure": "Tools And Infrastructure",
            "tools": "Tools",
            "concepts": "Concepts",
        }
        for cat_key, skills in skills_dict.items():
            if not skills:
                continue
            cat_name = category_labels.get(cat_key, cat_key.replace("_", " ").title())
            valid_skills = [str(s).strip() for s in skills if str(s).strip()]
            if valid_skills:
                skill_text = ", ".join(valid_skills)
                story.append(Paragraph(f"<b>{cat_name}:</b> {skill_text}", body_style))
        story.append(Spacer(1, spacer_small))

    # 4. Work Experience - Skip empty location or dates cleanly
    exp_list = content.get("experience", [])
    if exp_list:
        story.append(Paragraph("EXPERIENCE", section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=rule_color, spaceAfter=spacer_small))
        for exp in exp_list:
            company = str(exp.get("company") or "").strip()
            role = str(exp.get("role") or "").strip()
            location = str(exp.get("location") or "").strip()
            start_date = str(exp.get("start_date") or "").strip()
            end_date = str(exp.get("end_date") or "").strip()
            dates = f"{start_date} – {end_date}".strip(" –")

            loc_str = f" &nbsp;•&nbsp; {location}" if location else ""
            date_str = f" <font color='#6B7280'>({dates})</font>" if dates else ""
            header_line = f"<b>{role}</b> &nbsp;|&nbsp; <b>{company}</b>{loc_str}{date_str}"
            story.append(Paragraph(header_line, entry_title_style))

            for bullet in exp.get("bullets", []):
                b_text = str(bullet).strip()
                if b_text:
                    story.append(Paragraph(f"&bull;&nbsp; {b_text}", bullet_style))
        story.append(Spacer(1, spacer_small))

    # 5. Projects - Tech stack capped at 6 items, skip projects without bullets
    proj_list = content.get("projects", [])
    if proj_list:
        story.append(Paragraph("PROJECTS", section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=rule_color, spaceAfter=spacer_small))
        for proj in proj_list:
            # Skip any project that has no non-empty bullets
            valid_bullets = [str(b).strip() for b in proj.get("bullets", []) if str(b).strip()]
            if not valid_bullets:
                continue

            name = str(proj.get("name") or "").strip()
            raw_tech = [str(t).strip() for t in proj.get("tech_stack", []) if str(t).strip()]
            # Cap tech stack at 6 items to ensure single-line project heading
            capped_tech = raw_tech[:6]
            tech_stack_str = ", ".join(capped_tech)

            start_date = str(proj.get("start_date") or "").strip()
            end_date = str(proj.get("end_date") or "").strip()
            dates = f"{start_date} – {end_date}".strip(" –")

            tech_str = f" &nbsp;[{tech_stack_str}]" if tech_stack_str else ""
            date_str = f" <font color='#6B7280'>({dates})</font>" if dates else ""
            header_line = f"<b>{name}</b>{tech_str}{date_str}"
            story.append(Paragraph(header_line, entry_title_style))

            for b_text in valid_bullets:
                story.append(Paragraph(f"&bull;&nbsp; {b_text}", bullet_style))
        story.append(Spacer(1, spacer_small))

    # 6. Certifications & Achievements - Skip empty date, issuer, desc with no stray separators
    certs = content.get("certifications", [])
    achievements = content.get("achievements", [])
    if certs or achievements:
        story.append(Paragraph("CERTIFICATIONS & ACHIEVEMENTS", section_style))
        story.append(HRFlowable(width="100%", thickness=0.5, color=rule_color, spaceAfter=spacer_small))
        for cert in certs:
            c_name = str(cert.get("name") or "").strip()
            if not c_name:
                continue
            c_issuer = str(cert.get("issuer") or "").strip()
            c_date = str(cert.get("date") or "").strip()

            line_parts = [f"&bull;&nbsp; <b>{c_name}</b>"]
            if c_issuer:
                line_parts.append(f"— {c_issuer}")
            if c_date:
                line_parts.append(f"<font color='#6B7280'>({c_date})</font>")
            story.append(Paragraph(" ".join(line_parts), body_style))

        for ach in achievements:
            title = str(ach.get("title") or "").strip()
            if not title:
                continue
            desc = str(ach.get("description") or "").strip()
            date = str(ach.get("date") or "").strip()

            line_parts = [f"&bull;&nbsp; <b>{title}</b>"]
            if desc:
                line_parts.append(f"— {desc}")
            if date:
                line_parts.append(f"<font color='#6B7280'>({date})</font>")
            story.append(Paragraph(" ".join(line_parts), body_style))

    return story


def compute_story_height(story: list[Any], avail_width: float, avail_height: float) -> float:
    """Calculate the total vertical height of a list of flowables."""
    total_height = 0.0
    for flowable in story:
        _, h = flowable.wrap(avail_width, avail_height)
        total_height += h
    return total_height


def render_tailored_pdf(content: dict[str, Any], output_path: Path) -> Path:
    """Render resume content to a 1-page, text-selectable PDF.

    Automatically scales content down if it overflows beyond 1 page.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Margins: 0.45 inches (32.4 pt)
    margin = 0.45 * inch
    avail_width = letter[0] - 2 * margin
    scales_to_try = [1.0, 0.94, 0.88, 0.82]

    for scale in scales_to_try:
        story = build_resume_story(content, scale=scale, avail_width=avail_width)

        doc = SimpleDocTemplate(
            str(output_path),
            pagesize=letter,
            leftMargin=margin,
            rightMargin=margin,
            topMargin=margin,
            bottomMargin=margin,
        )

        canvas_tracker = SinglePageCanvas
        doc.build(story, canvasmaker=canvas_tracker)

        if doc.page == 1:
            break

    return output_path
