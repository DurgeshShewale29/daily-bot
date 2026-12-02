"""Resume tailoring engine enforcing strict fact preservation."""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.llm import generate
from app.resume.render import build_resume_story, compute_story_height
from app.resume.skills_config import (
    get_candidate_skill_evidence,
    normalize_skill,
    resolve_canonical_concept,
)

logger = logging.getLogger(__name__)

MASTER_RESUME_PATH = Path("data/master_resume.json")
EXAMPLE_RESUME_PATH = Path("data/master_resume.example.json")

# Common English syntax and functional words ignored when checking for novel words in bullets
COMMON_SYNTAX_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "using",
    "used", "via", "per", "all", "our", "are", "was", "were", "been", "has", "have",
    "had", "out", "its", "which", "who", "whom", "each", "both", "such", "than",
    "too", "very", "also", "about", "after", "before", "between", "under", "above",
    "upon", "then", "them", "they", "their", "more", "most", "some", "any", "other",
    "new", "well", "not", "only", "can", "will", "would", "should", "could", "may",
    "might", "must", "how", "what", "where", "when", "why", "just", "built", "engineered",
    "developed", "implemented", "designed", "created", "worked", "improved"
}

# ~150-200 common technologies for skill vocabulary
COMMON_TECHNOLOGIES: list[str] = [
    # Languages
    "Python", "Java", "C", "C++", "C#", "JavaScript", "TypeScript", "Go", "Golang", "Rust",
    "Ruby", "PHP", "Swift", "Kotlin", "Scala", "R", "Dart", "Perl", "Bash", "Shell",
    "PowerShell", "SQL", "HTML", "CSS", "Sass", "SCSS", "Lua", "Julia", "Haskell", "Elixir",
    "Clojure", "Assembly", "MATLAB", "Solidity",
    # Frontend & Web
    "React", "React.js", "Angular", "Vue", "Vue.js", "Svelte", "Next.js", "Nuxt.js",
    "Gatsby", "Tailwind CSS", "Bootstrap", "jQuery", "Redux", "MobX", "Zustand", "HTML5",
    "CSS3", "Webpack", "Vite", "Babel", "GraphQL", "REST API", "REST", "SOAP", "gRPC",
    "WebSockets",
    # Backend & Frameworks
    "Node.js", "Express", "Express.js", "NestJS", "Django", "FastAPI", "Flask", "Spring",
    "Spring Boot", "Ruby on Rails", "Rails", "Laravel", "ASP.NET", ".NET", ".NET Core",
    "Gin", "Fiber", "Ktor", "Phoenix", "Rocket", "Actix", "Micronaut",
    # Databases & Caching
    "MySQL", "PostgreSQL", "Postgres", "SQLite", "MongoDB", "Redis", "Elasticsearch",
    "Cassandra", "DynamoDB", "Oracle", "MariaDB", "CouchDB", "Neo4j", "Firebase",
    "Firestore", "Supabase", "Snowflake", "BigQuery", "Memcached",
    # Cloud & Infrastructure
    "AWS", "Amazon Web Services", "Azure", "Microsoft Azure", "GCP", "Google Cloud",
    "Docker", "Kubernetes", "K8s", "Terraform", "Ansible", "Jenkins", "GitHub Actions",
    "GitLab CI", "CircleCI", "Linux", "Unix", "Nginx", "Apache", "Helm", "Prometheus",
    "Grafana", "Datadog", "Serverless", "Cloudflare", "Vercel", "Render", "Railway", "Heroku",
    # AI / ML / Data
    "Machine Learning", "Deep Learning", "Artificial Intelligence", "NLP", "Natural Language Processing",
    "Computer Vision", "Data Science", "TensorFlow", "PyTorch", "Keras", "Scikit-Learn",
    "Pandas", "NumPy", "OpenCV", "LLM", "Large Language Model", "LangChain", "LlamaIndex",
    "Hugging Face", "OpenAI", "Claude", "ChatGPT", "RAG", "Vector Search", "Pinecone",
    "ChromaDB", "Weaviate", "Milvus", "Tesseract", "spaCy", "NLTK", "Transformers",
    "Prompt Engineering", "Fine-Tuning",
    # Tools, Testing & Architecture
    "Git", "GitHub", "GitLab", "Bitbucket", "Jira", "Confluence", "Postman", "Insomnia",
    "Figma", "Swagger", "Cursor", "GitHub Copilot", "Copilot", "Pytest", "Jest", "Mocha",
    "Cypress", "Selenium", "Playwright", "JUnit", "CI/CD", "Microservices", "System Design",
    "OOP", "DSA", "JWT", "OAuth", "Apache Kafka", "Kafka", "RabbitMQ", "Celery",
    "Apache Spark", "Spark", "Hadoop", "Airflow"
]

JD_SIGNAL_PATTERNS: list[tuple[str, str]] = [
    ("requirements", r"\brequirements?\b"),
    ("responsibilities", r"\bresponsibilit(?:y|ies)\b"),
    ("qualifications", r"\bqualifications?\b"),
    ("experience", r"\bexperience[ds]?\b"),
    ("skills", r"\bskills?\b"),
    ("role", r"\broles?\b"),
    ("position", r"\bpositions?\b"),
    ("candidate", r"\bcandidates?\b"),
    ("years", r"\byears?\b"),
    ("eligibility", r"\beligibility\b"),
    ("we are looking", r"\bwe\s+are\s+looking\b"),
    ("you will", r"\byou\s+will\b"),
    ("apply", r"\bapply\b"),
    ("job description", r"\bjob\s+description\b"),
    ("preferred", r"\bpreferred\b"),
    ("must have", r"\bmust\s+have\b"),
    ("degree", r"\bdegrees?\b"),
]

INVALID_JD_REFUSAL_MESSAGE = (
    "That doesn't look like a job description. It should name the role and list requirements or responsibilities."
)


@dataclass
class MatchReport:
    """Evaluation of resume against job description."""

    score: int
    matched_skills: list[str]
    missing_skills: list[str]
    reasoning: str
    risks: str | None = None


@dataclass
class TailoredResumeResult:
    """Complete result of resume tailoring process."""

    match_report: MatchReport
    tailored_content: dict[str, Any]
    warnings: list[str]


def load_master_resume(path: Path | None = None) -> dict[str, Any]:
    """Load master resume JSON, falling back to example if main file is missing."""
    if path and path.is_file():
        target = path
    elif MASTER_RESUME_PATH.is_file():
        target = MASTER_RESUME_PATH
    elif EXAMPLE_RESUME_PATH.is_file():
        target = EXAMPLE_RESUME_PATH
    else:
        raise FileNotFoundError(
            "Neither data/master_resume.json nor data/master_resume.example.json found."
        )

    with open(target, "r", encoding="utf-8") as f:
        return json.load(f)


def _extract_numbers(text: str) -> set[str]:
    """Extract numeric tokens, percentages, and ordinals from text."""
    tokens = re.findall(r"\b\d+(?:\.\d+)?%?\b|\b\d+(?:st|nd|rd|th)\b", text, re.IGNORECASE)
    return {t.lower() for t in tokens}


def _extract_words(text: str) -> set[str]:
    """Extract lowercase alphanumeric words (length >= 3) ignoring punctuation."""
    return set(re.findall(r"\b[a-zA-Z]{3,}\b", text.lower()))


def _strip_markdown_code_fences(text: str) -> str:
    """Remove markdown json code blocks if present."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def is_skill_explicitly_in_jd(skill: str, jd_text: str) -> bool:
    """Check if a skill is explicitly named in the JD (case-insensitive text match).
    
    Prevents false positive substring matches (e.g. 'GitHub' matching 'GitHub Copilot').
    """
    s = skill.strip()
    if not s or not jd_text:
        return False
    s_lower = s.lower()

    # Rule: Do not treat 'GitHub' as a match for 'GitHub Copilot'
    if s_lower == "github":
        matches = list(re.finditer(r"\bgithub\b", jd_text, re.IGNORECASE))
        if not matches:
            return False
        # Match only if at least one occurrence is not followed by 'copilot'
        return any(
            not jd_text[m.end() : m.end() + 20].lower().strip().startswith("copilot")
            for m in matches
        )

    # Word boundary for single letters or symbols like C, C++, C#, .NET
    if s_lower == "c":
        return bool(re.search(r"\bc\b(?![+#])", jd_text, re.IGNORECASE))
    if s_lower == "c++":
        return bool(re.search(r"(?:\b|(?<=\s))c\+\+(?:\b|(?=\s|[.,;:\)]))", jd_text, re.IGNORECASE))
    if s_lower == "c#":
        return bool(re.search(r"(?:\b|(?<=\s))c\#(?:\b|(?=\s|[.,;:\)]))", jd_text, re.IGNORECASE))
    if s_lower in (".net", "dotnet"):
        return bool(re.search(r"(?:\.net\b|\bdotnet\b)", jd_text, re.IGNORECASE))
    if s_lower == "r":
        return bool(re.search(r"\br\b", jd_text, re.IGNORECASE))
    if s_lower == "go":
        return bool(re.search(r"\bgolang\b|(?:\bgo\b(?=\s*(?:developer|engineer|language|backend|programming)))", jd_text, re.IGNORECASE))

    pattern = r"\b" + re.escape(s) + r"\b"
    return bool(re.search(pattern, jd_text, re.IGNORECASE))


def build_skill_vocabulary(master: dict[str, Any] | None = None) -> list[str]:
    """Build unified skill vocabulary from master resume skills plus ~150 common technologies."""
    vocab_set: set[str] = set()

    if master is None:
        try:
            master = load_master_resume()
        except Exception:
            master = {}

    for cat, skills in master.get("skills", {}).items():
        if isinstance(skills, list):
            for s in skills:
                clean_s = str(s).strip()
                if clean_s:
                    vocab_set.add(clean_s)

    for tech in COMMON_TECHNOLOGIES:
        clean_t = str(tech).strip()
        if clean_t:
            vocab_set.add(clean_t)

    # Sort descending by length so longer phrases match before substrings
    return sorted(vocab_set, key=lambda x: (len(x), x), reverse=True)


def get_matched_vocabulary_skills(jd_text: str, vocab: list[str]) -> list[str]:
    """Find all distinct skills from vocabulary explicitly named in the JD text."""
    matched = []
    seen_lower = set()
    for skill in vocab:
        if skill.lower() in seen_lower:
            continue
        if is_skill_explicitly_in_jd(skill, jd_text):
            matched.append(skill)
            seen_lower.add(skill.lower())
    return matched


def validate_jd_text(
    jd_text: str, master: dict[str, Any] | None = None
) -> tuple[bool, str, list[str], list[str]]:
    """Validate that text is a genuine job description before making any LLM call.
    
    Checks:
    1. At least 3 distinct JD signals (words like requirements, responsibilities, qualifications, experience, skills, etc.).
    2. At least 2 distinct skills or technologies from the skill vocabulary.
    
    Returns (is_valid, refusal_message, matched_signals, matched_skills).
    """
    if not jd_text or not jd_text.strip():
        return False, INVALID_JD_REFUSAL_MESSAGE, [], []

    matched_signals = []
    for signal_name, pattern in JD_SIGNAL_PATTERNS:
        if re.search(pattern, jd_text, re.IGNORECASE):
            matched_signals.append(signal_name)

    vocab = build_skill_vocabulary(master)
    matched_skills = get_matched_vocabulary_skills(jd_text, vocab)

    is_valid = len(matched_signals) >= 3 and len(matched_skills) >= 2
    if is_valid:
        return True, "", matched_signals, matched_skills

    return False, INVALID_JD_REFUSAL_MESSAGE, matched_signals, matched_skills


def build_ordered_skills_dict(master: dict[str, Any], jd_text: str) -> dict[str, list[str]]:
    """Print every skill group in master resume skills, including ai_and_llm.
    
    Order groups by relevance to the JD, and within a group put JD-named skills first.
    """
    raw_skills = master.get("skills", {})
    jd_lower = jd_text.lower()

    group_items = []
    for cat_key, skills in raw_skills.items():
        if not isinstance(skills, list) or not skills:
            continue
        named_in_jd = []
        others = []
        for sk in skills:
            clean_s = str(sk).strip()
            if not clean_s:
                continue
            if is_skill_explicitly_in_jd(clean_s, jd_text):
                named_in_jd.append(clean_s)
            else:
                others.append(clean_s)

        ordered_group_skills = named_in_jd + others
        if not ordered_group_skills:
            continue

        relevance_score = float(len(named_in_jd))
        cat_words = cat_key.lower().replace("_", " ").split()
        if any(w in jd_lower for w in cat_words if len(w) > 2):
            relevance_score += 0.5

        group_items.append((relevance_score, cat_key, ordered_group_skills))

    # Sort groups descending by relevance score (stable sort preserves default category ordering for ties)
    group_items.sort(key=lambda item: item[0], reverse=True)

    return {cat_key: skills for _, cat_key, skills in group_items}


MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "september": 9, "sept": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}


def parse_month_year(date_str: str) -> tuple[int, int] | None:
    """Parse 'May 2026', '05/2026', etc. into (year, month)."""
    if not date_str:
        return None
    cleaned = date_str.strip().lower()
    m = re.search(r"([a-z]+)\s*(\d{4})", cleaned)
    if m:
        month_prefix = m.group(1)[:3]
        month_num = MONTH_NAMES.get(month_prefix)
        year_num = int(m.group(2))
        if month_num:
            return (year_num, month_num)
    return None


def compute_months_inclusive(start_date: str, end_date: str) -> int:
    """Compute number of months between start and end date, inclusive."""
    ps = parse_month_year(start_date)
    pe = parse_month_year(end_date)
    if ps and pe:
        diff = (pe[0] - ps[0]) * 12 + (pe[1] - ps[1]) + 1
        return max(1, diff)
    return 0


def sanitize_master_for_llm(master: dict[str, Any]) -> dict[str, Any]:
    """Strip sensitive contact details (email, phone, links) before passing master resume to LLMs."""
    sanitized = json.loads(json.dumps(master))
    if "contact" in sanitized:
        sanitized["contact"] = {
            "name": sanitized["contact"].get("name", "Candidate"),
            "location": sanitized["contact"].get("location", ""),
        }
    return sanitized


def check_experience_and_education_risks(
    master: dict[str, Any], jd_text: str
) -> tuple[str | None, bool, bool]:
    """Extract required experience and degree status from JD.
    
    Returns (risk_line, cap_exp, cap_deg) where:
    - cap_exp is True when experience gap > 1 year (caps score at 75).
    - cap_deg is True when required degree is incomplete (caps score at 85).
    Never states experience years that are not in the master resume.
    Shows consistent derivation: months between start and end, inclusive.
    """
    exp_list = master.get("experience", [])
    total_months = 0
    company_breakdowns = []
    all_internships = True
    for exp in exp_list:
        role = str(exp.get("role", "")).lower()
        if "intern" not in role:
            all_internships = False
        m = compute_months_inclusive(exp.get("start_date", ""), exp.get("end_date", ""))
        if m > 0:
            total_months += m
            comp = exp.get("company", "").strip()
            if comp:
                company_breakdowns.append(f"{comp} {m}")
        else:
            comp = exp.get("company", "").strip()
            if comp:
                company_breakdowns.append(f"{comp} (duration unstated)")

    breakdown_text = f" ({', '.join(company_breakdowns)})" if company_breakdowns else ""
    cand_years = total_months / 12.0
    cand_exp_desc = f"about {total_months} months{breakdown_text}"

    incomplete_degree = False
    cand_degree_info = ""
    for edu in master.get("education", []):
        end_d = str(edu.get("end_date", "")).strip().lower()
        deg = str(edu.get("degree", "")).strip()
        gpa = str(edu.get("gpa", "")).strip()
        if "present" in end_d or "ongoing" in end_d or "year" in gpa.lower():
            incomplete_degree = True
            cand_degree_info = f"{deg} is ongoing ({gpa}, {edu.get('end_date')})"
            break

    range_match = re.search(r"(\d+)\s*(?:-|to)\s*(\d+)\s*\+?\s*years?(?:\s+(?:of\s+)?(?:relevant\s+)?experience)?", jd_text, re.IGNORECASE)
    plus_match = re.search(r"(\d+)\s*\+\s*years?(?:\s+(?:of\s+)?(?:relevant\s+)?experience)?", jd_text, re.IGNORECASE)
    single_match = re.search(
        r"(?:requires?|minimum|at\s+least|with)\s+(\d+)\+?\s*years?(?:\s+of)?(?:\s+relevant)?\s+experience\b",
        jd_text,
        re.IGNORECASE,
    )
    if not single_match:
        single_match = re.search(
            r"\b(\d+)\+?\s*years?(?:\s+of)?\s+(?:relevant\s+)?experience\b",
            jd_text,
            re.IGNORECASE,
        )
    if not single_match:
        single_match = re.search(
            r"(?:experience|experience\s+required)[:\s]+(\d+)\+?\s*years?\b",
            jd_text,
            re.IGNORECASE,
        )
    fresher_match = re.search(r"\b(?:fresher|freshers|0\s*-\s*1\s*years?)\b", jd_text, re.IGNORECASE)

    req_str = ""
    req_min = 0.0
    req_max = 0.0
    if range_match:
        req_min = float(range_match.group(1))
        req_max = float(range_match.group(2))
        req_str = f"{int(req_min)}-{int(req_max)} years"
    elif plus_match:
        req_min = float(plus_match.group(1))
        req_max = req_min + 2.0
        req_str = f"{int(req_min)}+ years"
    elif single_match and not fresher_match:
        req_min = float(single_match.group(1))
        req_max = req_min
        req_str = f"{int(req_min)} years"
    elif fresher_match:
        req_min = 0.0
        req_max = 1.0
        req_str = "0-1 years"

    risks = []
    cap_exp = False
    cap_deg = False

    if req_str:
        if req_min > cand_years or (req_min >= 1.0 and all_internships):
            risks.append(f"JD asks {req_str}; resume shows {cand_exp_desc}")
            exp_gap = max(req_min - cand_years, (req_min + req_max) / 2.0 - cand_years)
            if exp_gap > 1.0:
                cap_exp = True

    degree_pattern = r"\b(?:bachelor(?:'s)?|b\.?tech|b\.e\.|b\.sc|degree|undergraduate|graduate)\b"
    if incomplete_degree and re.search(degree_pattern, jd_text, re.IGNORECASE):
        risks.append(cand_degree_info)
        cap_deg = True

    risk_line = ". ".join(risks) if risks else None
    return risk_line, cap_exp, cap_deg


def sort_tech_stack_by_relevance(tech_stack: list[str], jd_text: str) -> list[str]:
    """Sort project tech stack so JD-matching skills appear first, then cap at 6 items."""
    matches = []
    others = []
    for t in tech_stack:
        t_clean = str(t).strip()
        if not t_clean:
            continue
        if is_skill_explicitly_in_jd(t_clean, jd_text):
            matches.append(t_clean)
        else:
            others.append(t_clean)
    return (matches + others)[:6]


def build_tailoring_prompt(master: dict[str, Any], jd_text: str) -> str:
    """Construct LLM prompt for extracting JD requirements and tailoring resume bullets."""
    return f"""You are an ATS resume extractor and tailor for a B.Tech student.

JOB DESCRIPTION:
{jd_text}

MASTER RESUME (SOURCE OF TRUTH):
{json.dumps(master, indent=2)}

TASK:
1. Extract the role title, required skills, preferred skills, required years of experience, and required degree from the JD.
2. Select the most relevant experiences and projects from the master resume (freshers should include all their internships).
3. Reword bullets to align with the JD's phrasing and priorities, but KEEP EVERY FACT TRUE.

EXTRACTION RULES:
- In 'required_skills' and 'preferred_skills', list ONLY specific technical skills, programming languages, frameworks, libraries, databases, cloud platforms, dev tools, and core computer science concepts that are EXPLICITLY named in the JD text.
- Do NOT extract broad domain knowledge, soft skills, or generic job responsibilities (e.g. do NOT extract 'Manufacturing Domain Knowledge', 'communication skills', 'problem-solving', 'UI development', or 'database development').
- DO NOT infer or invent skills. If a skill does not appear verbatim in the JD, DO NOT list it.
- Extract 'role_title' as the job title named in the JD.
- Extract 'years_of_experience' as stated in the JD (e.g. "1-3 years", "0-1 years", "Fresher").
- Extract 'degree_required' as stated in the JD (e.g. "Bachelor's degree in Computer Science or related").

STRICT FACT PRESERVATION RULES:
- DO NOT invent skills, projects, employers, degrees, dates, metrics, or numbers.
- Every project name, employer, degree, skill, and number in your output MUST already exist in the master resume.
- Keep numbers strictly identical to the master resume.
- Skip any project that has no bullets.

STRICT BULLET REWORDING RULES:
- Bullets may ONLY be shortened, reordered, or have JD keywords swapped in where the original meaning is unchanged.
- DO NOT add new clauses, outcomes, metrics, or claims that are not in the original bullet text.
- DO NOT add buzzwords or flattering adjectives like "robust", "seamless", "secure", "scalable", "dynamic", "cutting-edge", or "unprecedented" unless they were already in the original master bullet text.

OUTPUT FORMAT:
Return ONLY a valid JSON object with no markdown code fences, matching this schema:
{{
  "role_title": "Role Title from JD",
  "required_skills": ["Skill1", "Skill2"],
  "preferred_skills": ["Skill3", "Skill4"],
  "years_of_experience": "1-3 years",
  "degree_required": "Bachelor's degree",
  "tailored_resume": {{
    "experience": [
      {{
        "company": "Company Name",
        "role": "Role Name",
        "location": "Location",
        "start_date": "Start Date",
        "end_date": "End Date",
        "bullets": ["reworded bullet 1", "reworded bullet 2"]
      }}
    ],
    "projects": [
      {{
        "name": "Project Name",
        "tech_stack": ["Tech1", "Tech2"],
        "start_date": "Date",
        "end_date": "Date",
        "bullets": ["reworded bullet 1", "reworded bullet 2"]
      }}
    ]
  }}
}}
"""


def _is_skill_in_preferred_context(skill: str, text: str) -> bool:
    """Check if skill appears in a line or clause marked preferred, nice-to-have, bonus, or plus."""
    for line in text.splitlines():
        line_lower = line.lower()
        if any(marker in line_lower for marker in ("preferred", "nice to have", "good to have", "plus", "bonus")):
            if is_skill_explicitly_in_jd(skill, line):
                return True
    return False


def compute_match_report_in_code(
    extracted_required: list[str],
    extracted_preferred: list[str],
    master: dict[str, Any],
    jd_text: str,
) -> tuple[MatchReport, list[str]]:
    """Compute match report, scoring, and reasoning strictly in code without LLM invention."""
    warnings: list[str] = []

    # 1. Verify extracted skills appear in JD text
    raw_verified_required: list[str] = []
    seen_raw_lower: set[str] = set()

    for s in extracted_required:
        clean_s = str(s).strip()
        if not clean_s:
            continue
        if is_skill_explicitly_in_jd(clean_s, jd_text):
            if clean_s.lower() not in seen_raw_lower:
                raw_verified_required.append(clean_s)
                seen_raw_lower.add(clean_s.lower())
        else:
            warnings.append(f"Dropped extracted skill not in JD: '{clean_s}'")

    raw_verified_preferred: list[str] = []
    for s in extracted_preferred:
        clean_s = str(s).strip()
        if not clean_s:
            continue
        if is_skill_explicitly_in_jd(clean_s, jd_text):
            if clean_s.lower() not in seen_raw_lower:
                raw_verified_preferred.append(clean_s)
                seen_raw_lower.add(clean_s.lower())
        else:
            warnings.append(f"Dropped extracted skill not in JD: '{clean_s}' (inferred missing skill)")

    # 2. Canonical concept mapping and deduplication
    canonical_required: list[str] = []
    seen_canonical: set[str] = set()
    seen_norm: set[str] = set()

    for s in raw_verified_required:
        concept = resolve_canonical_concept(s)
        norm = normalize_skill(concept)
        if concept not in seen_canonical and norm not in seen_norm:
            canonical_required.append(concept)
            seen_canonical.add(concept)
            seen_norm.add(norm)

    canonical_preferred: list[str] = []
    for s in raw_verified_preferred:
        concept = resolve_canonical_concept(s)
        norm = normalize_skill(concept)
        if concept not in seen_canonical and norm not in seen_norm:
            canonical_preferred.append(concept)
            seen_canonical.add(concept)
            seen_norm.add(norm)

    # 3. Supplement with master skills or project tech explicitly in JD text
    for cat, skills in master.get("skills", {}).items():
        if isinstance(skills, list):
            for sk in skills:
                clean_sk = str(sk).strip()
                if is_skill_explicitly_in_jd(clean_sk, jd_text):
                    concept = resolve_canonical_concept(clean_sk)
                    norm = normalize_skill(concept)
                    if concept not in seen_canonical and norm not in seen_norm:
                        if _is_skill_in_preferred_context(clean_sk, jd_text):
                            canonical_preferred.append(concept)
                        else:
                            canonical_required.append(concept)
                        seen_canonical.add(concept)
                        seen_norm.add(norm)

    for proj in master.get("projects", []):
        for pt in proj.get("tech_stack", []):
            clean_pt = str(pt).strip()
            if is_skill_explicitly_in_jd(clean_pt, jd_text):
                concept = resolve_canonical_concept(clean_pt)
                norm = normalize_skill(concept)
                if concept not in seen_canonical and norm not in seen_norm:
                    if _is_skill_in_preferred_context(clean_pt, jd_text):
                        canonical_preferred.append(concept)
                    else:
                        canonical_required.append(concept)
                    seen_canonical.add(concept)
                    seen_norm.add(norm)

    # 4. Partition into matched and missing using get_candidate_skill_evidence
    matched_skills: list[str] = []
    missing_skills: list[str] = []
    matched_required: list[str] = []
    matched_preferred: list[str] = []

    for concept in canonical_required:
        is_matched, ev_type = get_candidate_skill_evidence(concept, master)
        if is_matched:
            display_name = f"{concept} (used in projects)" if ev_type == "project" else concept
            matched_skills.append(display_name)
            matched_required.append(concept)
        else:
            missing_skills.append(concept)

    for concept in canonical_preferred:
        is_matched, ev_type = get_candidate_skill_evidence(concept, master)
        if is_matched:
            display_name = f"{concept} (used in projects)" if ev_type == "project" else concept
            matched_skills.append(display_name)
            matched_preferred.append(concept)
        else:
            missing_skills.append(concept)

    # 5. Compute weighted score: required counts 2x, preferred counts 1x
    total_weight = 2 * len(canonical_required) + 1 * len(canonical_preferred)
    earned_weight = 2 * len(matched_required) + 1 * len(matched_preferred)

    if total_weight > 0:
        raw_score = round((earned_weight / total_weight) * 100)
    else:
        raw_score = 0

    score = max(0, min(100, raw_score))

    # 6. Apply score caps: only record 'capped at' if the cap actually lowered the score
    risk_line, cap_exp, cap_deg = check_experience_and_education_risks(master, jd_text)
    effective_caps = []
    if cap_exp and score > 75:
        score = 75
        effective_caps.append("experience gap (> 1 year)")
    if cap_deg and score > 85:
        score = 85
        effective_caps.append("ongoing degree")

    # 7. Generate plain reasoning from numbers (no LLM invention)
    total_skills = len(canonical_required) + len(canonical_preferred)
    if total_skills < 3:
        reasoning = "Few skills named in this JD, score is low confidence."
    else:
        match_pct = round((len(matched_skills) / total_skills) * 100)
        if canonical_preferred:
            s1 = (
                f"Matched {len(matched_skills)} of {total_skills} skills ({match_pct}%), "
                f"including {len(matched_required)} of {len(canonical_required)} required "
                f"and {len(matched_preferred)} of {len(canonical_preferred)} preferred skills."
            )
        else:
            s1 = (
                f"Matched {len(matched_skills)} of {total_skills} skills ({match_pct}%), "
                f"including {len(matched_required)} of {len(canonical_required)} required skills."
            )

        if effective_caps:
            reasoning = s1 + f" Score capped at {score} due to {' and '.join(effective_caps)}."
        else:
            reasoning = s1

    match_report = MatchReport(
        score=score,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        reasoning=reasoning,
        risks=risk_line,
    )
    return match_report, warnings


def validate_tailored_output(
    raw_data: dict[str, Any], master: dict[str, Any], jd_text: str = ""
) -> tuple[dict[str, Any], MatchReport, list[str]]:
    """Strictly validate that no invented content exists in the tailored resume.

    - Every skill must exist in the master skills lists.
    - Every project, employer, and degree must exist in the master resume.
    - Bullets must not contain unverified numbers or novel words not in master bullet or JD.
    """
    warnings: list[str] = []

    # 1. Collect authorized facts and tokens from master resume
    master_json_str = json.dumps(master)
    allowed_numbers = _extract_numbers(master_json_str)

    master_skills_list_set: set[str] = set()
    for cat, skill_list in master.get("skills", {}).items():
        if isinstance(skill_list, list):
            for s in skill_list:
                master_skills_list_set.add(s.strip().lower())

    master_companies = {
        e.get("company", "").strip().lower() for e in master.get("experience", [])
    }
    master_projects = {
        p.get("name", "").strip().lower(): p for p in master.get("projects", [])
    }

    jd_words = _extract_words(jd_text)

    # 2. Compute Match Report in code
    raw_required = (
        raw_data.get("required_skills")
        or raw_data.get("extraction", {}).get("required_skills")
        or raw_data.get("match_report", {}).get("matched_skills", [])
    )
    raw_preferred = (
        raw_data.get("preferred_skills")
        or raw_data.get("extraction", {}).get("preferred_skills")
        or []
    )

    # If legacy match_report had missing_skills, include them if required_skills is otherwise empty
    if not raw_data.get("required_skills") and raw_data.get("match_report", {}).get("missing_skills"):
        legacy_missing = raw_data.get("match_report", {}).get("missing_skills", [])
        raw_preferred = list(raw_preferred) + [m for m in legacy_missing if m not in raw_required]

    match_report, report_warnings = compute_match_report_in_code(
        extracted_required=list(raw_required),
        extracted_preferred=list(raw_preferred),
        master=master,
        jd_text=jd_text,
    )
    warnings.extend(report_warnings)

    # 3. Validate Tailored Resume Content
    raw_resume = raw_data.get("tailored_resume") or {}

    validated_content: dict[str, Any] = {
        "contact": master.get("contact", {}),
        "education": master.get("education", []),
        "certifications": master.get("certifications", []),
        "achievements": master.get("achievements", []),
    }

    # Print every skill group in master resume, including ai_and_llm,
    # ordered by relevance to the JD with JD-named skills first.
    validated_content["skills"] = build_ordered_skills_dict(master, jd_text)

    # Validate Experience
    validated_experience: list[dict[str, Any]] = []
    raw_exp = raw_resume.get("experience") or master.get("experience", [])
    for exp in raw_exp:
        company = exp.get("company", "").strip()
        if company.lower() not in master_companies:
            warnings.append(f"Dropped unverified employer: '{company}'")
            continue

        master_exp = next(
            (e for e in master.get("experience", []) if e.get("company", "").strip().lower() == company.lower()),
            None,
        )

        master_exp_words = set()
        if master_exp:
            master_exp_words = _extract_words(" ".join(master_exp.get("bullets", [])))

        valid_bullets: list[str] = []
        for bullet in exp.get("bullets", []):
            bullet_str = str(bullet).strip()
            if not bullet_str:
                continue

            # Number check
            bullet_nums = _extract_numbers(bullet_str)
            unverified_nums = bullet_nums - allowed_numbers
            if unverified_nums:
                warnings.append(
                    f"Reverted bullet in '{company}' with unverified number(s) {unverified_nums}"
                )
                if master_exp and master_exp.get("bullets"):
                    valid_bullets.append(master_exp["bullets"][0])
                continue

            # Word check: flag words not present in original bullet or JD
            if master_exp_words:
                bullet_words = _extract_words(bullet_str)
                novel_words = bullet_words - master_exp_words - jd_words - COMMON_SYNTAX_WORDS
                if novel_words:
                    warnings.append(
                        f"Bullet in experience '{company}' contains words not in master bullet or JD: {sorted(novel_words)} - \"{bullet_str}\""
                    )

            valid_bullets.append(bullet_str)

        clean_exp = dict(exp)
        clean_exp["bullets"] = valid_bullets
        validated_experience.append(clean_exp)
    validated_content["experience"] = validated_experience

    # Validate Projects
    validated_projects: list[dict[str, Any]] = []
    raw_proj = raw_resume.get("projects") or master.get("projects", [])
    for proj in raw_proj:
        proj_name = proj.get("name", "").strip()
        master_proj = master_projects.get(proj_name.lower())
        if not master_proj:
            warnings.append(f"Dropped unverified project: '{proj_name}'")
            continue

        allowed_proj_tech = {
            str(t).strip().lower() for t in master_proj.get("tech_stack", [])
        } | master_skills_list_set

        valid_tech = []
        for t in proj.get("tech_stack", []):
            clean_t = str(t).strip()
            if clean_t.lower() in allowed_proj_tech:
                valid_tech.append(clean_t)
            else:
                warnings.append(f"Dropped unverified tech '{clean_t}' from project '{proj_name}'")

        # Cap tech stack at 6 items sorted by relevance to JD
        capped_tech = sort_tech_stack_by_relevance(valid_tech, jd_text)

        master_proj_words = _extract_words(" ".join(master_proj.get("bullets", [])))

        valid_proj_bullets: list[str] = []
        for bullet in proj.get("bullets", []):
            bullet_str = str(bullet).strip()
            if not bullet_str:
                continue

            bullet_nums = _extract_numbers(bullet_str)
            unverified_nums = bullet_nums - allowed_numbers
            if unverified_nums:
                warnings.append(
                    f"Reverted bullet in project '{proj_name}' with unverified number(s) {unverified_nums}"
                )
                if master_proj.get("bullets"):
                    valid_proj_bullets.append(master_proj["bullets"][0])
                continue

            if master_proj_words:
                bullet_words = _extract_words(bullet_str)
                novel_words = bullet_words - master_proj_words - jd_words - COMMON_SYNTAX_WORDS
                if novel_words:
                    warnings.append(
                        f"Bullet in project '{proj_name}' contains words not in master bullet or JD: {sorted(novel_words)} - \"{bullet_str}\""
                    )

            valid_proj_bullets.append(bullet_str)

        if not valid_proj_bullets:
            continue

        clean_proj = dict(proj)
        clean_proj["tech_stack"] = capped_tech
        clean_proj["bullets"] = valid_proj_bullets
        clean_proj["link"] = master_proj.get("link", "")
        validated_projects.append(clean_proj)
    validated_content["projects"] = validated_projects

    return validated_content, match_report, warnings


def fill_free_space(
    content: dict[str, Any], master: dict[str, Any], jd_text: str
) -> dict[str, Any]:
    """Ensure all internships are kept and fill remaining page space (> 15% free) with top projects."""
    avail_w = 547.2
    avail_h = 727.2

    # 1. Guarantee all internships from master resume are included
    current_companies = {
        e.get("company", "").strip().lower() for e in content.get("experience", [])
    }
    for master_exp in master.get("experience", []):
        m_comp = master_exp.get("company", "").strip()
        if m_comp.lower() not in current_companies:
            content.setdefault("experience", []).append(dict(master_exp))
            current_companies.add(m_comp.lower())

    # 2. Check free space budget
    story = build_resume_story(content, scale=1.0, avail_width=avail_w)
    total_h = compute_story_height(story, avail_w, avail_h)
    free_ratio = (avail_h - total_h) / avail_h

    if free_ratio <= 0.15:
        return content

    # 3. If > 15% free space, add next most relevant project from master file
    current_proj_names = {
        p.get("name", "").strip().lower() for p in content.get("projects", [])
    }
    jd_words = _extract_words(jd_text)

    candidate_projects = []
    for p in master.get("projects", []):
        p_name = p.get("name", "").strip()
        # Skip any project that has no bullets
        p_bullets = [str(b).strip() for b in p.get("bullets", []) if str(b).strip()]
        if not p_bullets:
            continue
        if p_name.lower() not in current_proj_names:
            # Score by keyword overlap with JD
            p_text = f"{p_name} {' '.join(p.get('tech_stack', []))} {' '.join(p.get('bullets', []))}"
            p_words = _extract_words(p_text)
            overlap = len(p_words & jd_words)
            candidate_projects.append((overlap, p))

    # Sort descending by JD overlap
    candidate_projects.sort(key=lambda x: x[0], reverse=True)

    for _, proj_candidate in candidate_projects:
        clean_p = dict(proj_candidate)
        clean_p["tech_stack"] = sort_tech_stack_by_relevance(
            clean_p.get("tech_stack", []), jd_text
        )
        content.setdefault("projects", []).append(clean_p)

        # Check if it still fits on 1 page (allow scale down to 0.94)
        new_story = build_resume_story(content, scale=0.94, avail_width=avail_w)
        new_h = compute_story_height(new_story, avail_w, avail_h)
        if new_h > avail_h:
            # Revert if it overflows 1 page
            content["projects"].pop()
            break

        # Check if free space is now under 15%
        if (avail_h - new_h) / avail_h <= 0.15:
            break

    return content


def tailor_resume(
    jd_text: str, master_resume_path: Path | None = None
) -> TailoredResumeResult:
    """Tailor master resume for job description and validate output."""
    master = load_master_resume(master_resume_path)

    # 1. JD validity check before any LLM call
    is_valid, error_msg, signals, skills = validate_jd_text(jd_text, master=master)
    if not is_valid:
        raise ValueError(error_msg)

    prompt = build_tailoring_prompt(sanitize_master_for_llm(master), jd_text)
    system = "You are a professional ATS resume optimizer. Adhere strictly to the provided master facts."

    # First attempt
    raw_response = generate(prompt, system=system)
    cleaned_json = _strip_markdown_code_fences(raw_response)

    parsed: dict[str, Any] | None = None
    try:
        parsed = json.loads(cleaned_json)
    except json.JSONDecodeError:
        logger.warning("LLM returned invalid JSON on first attempt. Retrying once...")
        repair_prompt = (
            f"Your previous response was not valid JSON:\n\n{raw_response}\n\n"
            "Please return ONLY the valid JSON object with no markdown fences, no explanation, and no formatting errors."
        )
        retry_response = generate(repair_prompt, system=system)
        retry_cleaned = _strip_markdown_code_fences(retry_response)
        try:
            parsed = json.loads(retry_cleaned)
        except json.JSONDecodeError as exc:
            raise ValueError(
                "LLM failed to produce valid JSON after retry. Please try again with a cleaner job description."
            ) from exc

    if not isinstance(parsed, dict):
        raise ValueError("LLM returned non-object JSON.")

    validated_content, match_report, warnings = validate_tailored_output(
        parsed, master, jd_text=jd_text
    )

    # Fill free space if > 15% free space and guarantee all internships
    final_content = fill_free_space(validated_content, master, jd_text)

    return TailoredResumeResult(
        match_report=match_report,
        tailored_content=final_content,
        warnings=warnings,
    )
