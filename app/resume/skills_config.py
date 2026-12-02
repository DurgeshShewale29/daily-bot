"""Skills normalization, equivalence classes, and subsumption matching."""

import re
from typing import Any

# Bidirectional aliases: canonical concept name -> all equivalent names
# When JD lists any of these, it resolves to this canonical concept.
# When checking candidate skills, candidate having any alias matches it.
EQUIVALENCE_GROUPS: dict[str, list[str]] = {
    "JavaScript": ["js", "javascript"],
    "TypeScript": ["ts", "typescript"],
    "Node.js": ["node", "node js", "nodejs", "node.js"],
    "Next.js": ["nextjs", "next.js", "next js"],
    "React": ["reactjs", "react.js", "react"],
    "Angular": ["angularjs", "angular.js", "angular"],
    "Vue": ["vuejs", "vue.js", "vue"],
    "REST APIs": [
        "rest api",
        "rest apis",
        "restful api",
        "restful apis",
        "restful web service",
        "restful web services",
        "rest",
        "api",
        "apis",
        "web service",
        "web services",
        "rest endpoint",
        "rest endpoints",
    ],
    "JWT": [
        "jwt",
        "jwt auth",
        "jwt authentication",
        "jwt token",
        "jwt tokens",
        "json web token",
        "json web tokens",
    ],
    "Docker": ["docker", "containerization", "containers", "container"],
    "CI/CD": [
        "ci cd",
        "ci/cd",
        "continuous integration",
        "continuous deployment",
        "ci cd pipeline",
        "ci cd pipelines",
    ],
    "GitHub Copilot": [
        "github copilot",
        "copilot",
    ],
    "OOP": ["oop", "object oriented programming"],
    "DSA": [
        "dsa",
        "data structures and algorithms",
        "data structures & algorithms",
        "data structures",
        "algorithms",
    ],
    "System Design": ["system design", "systems design"],
    "Microservices": ["microservice", "microservices", "microservices architecture"],
    "Tailwind CSS": ["tailwind", "tailwind css", "tailwindcss"],
    "FastAPI": ["fastapi", "fast api"],
    "Spring Boot": ["spring boot", "springboot"],
    "PostgreSQL": ["postgresql", "postgres"],
    "HTML": ["html", "html5"],
    "CSS": ["css", "css3"],
}

# Directional subsumptions: JD Requirement -> List of candidate skills that fulfill it.
# Truthful direction only: candidate having MySQL/Postgres/SQLite fulfills SQL.
# Generic SQL does NOT fulfill MySQL.
SKILL_SUBSUMPTIONS: dict[str, list[str]] = {
    "SQL": [
        "mysql",
        "postgresql",
        "postgres",
        "sqlite",
        "sql server",
        "mariadb",
        "oracle",
        "pl/sql",
        "sql",
    ],
    "NoSQL": [
        "mongodb",
        "firebase",
        "redis",
        "dynamodb",
        "cassandra",
        "couchdb",
        "firestore",
        "nosql",
        "nosql database",
        "nosql databases",
    ],
    "NoSQL Databases": [
        "mongodb",
        "firebase",
        "redis",
        "dynamodb",
        "cassandra",
        "couchdb",
        "firestore",
        "nosql",
        "nosql database",
        "nosql databases",
    ],
}

# Special role / experience matchers:
# e.g. "Full Stack Development" is matched if any experience role or project title
# contains "full-stack" or "full stack".
SPECIAL_ROLE_MATCHERS: dict[str, list[str]] = {
    "Full Stack Development": [
        "full-stack",
        "full stack",
        "fullstack",
    ],
}


def normalize_skill(text: str) -> str:
    """Normalize skill name: lowercase, strip punctuation, treat '-' and spaces same, handle simple plurals."""
    if not text:
        return ""
    s = text.strip().lower()

    # Preserve special tech symbols
    if s in ("c++", "c#", ".net"):
        return s

    # Treat hyphens, underscores, slashes as spaces
    s = re.sub(r"[-_/]+", " ", s)
    # Remove punctuation
    s = re.sub(r"[^\w\s+#.]", "", s)
    s = re.sub(r"\s+", " ", s).strip()

    tokens = s.split()
    norm_tokens = []
    for t in tokens:
        # Simple plural handling
        if t == "apis":
            t = "api"
        elif t.endswith("ies") and len(t) > 4:
            t = t[:-3] + "y"
        elif t.endswith("es") and len(t) > 3 and t not in ("postgres", "express", "redis"):
            if t.endswith(("sses", "shes", "ches", "xes")):
                t = t[:-2]
            else:
                t = t[:-1]
        elif t.endswith("s") and len(t) > 2 and not t.endswith(("ss", "us", "as")):
            if t.endswith("is") and t not in ("redis",):
                t = t[:-1]
            elif not t.endswith("is") and t not in (
                "redis",
                "postgres",
                "express",
                "nodejs",
                "nextjs",
                "pandas",
                "jenkins",
                "k8s",
                "aws",
                "css",
                "dsa",
                "os",
            ):
                t = t[:-1]
        norm_tokens.append(t)
    return " ".join(norm_tokens)


# Build reverse mapping from normalized alias to canonical concept name
_NORM_ALIAS_TO_CANONICAL: dict[str, str] = {}
for canonical, aliases in EQUIVALENCE_GROUPS.items():
    _NORM_ALIAS_TO_CANONICAL[normalize_skill(canonical)] = canonical
    for a in aliases:
        _NORM_ALIAS_TO_CANONICAL[normalize_skill(a)] = canonical

# Map NoSQL Databases to canonical NoSQL
_NORM_ALIAS_TO_CANONICAL[normalize_skill("NoSQL Databases")] = "NoSQL"
_NORM_ALIAS_TO_CANONICAL[normalize_skill("NoSQL")] = "NoSQL"
_NORM_ALIAS_TO_CANONICAL[normalize_skill("SQL")] = "SQL"
_NORM_ALIAS_TO_CANONICAL[normalize_skill("Full Stack Development")] = "Full Stack Development"


def resolve_canonical_concept(skill_name: str) -> str:
    """Resolve a skill string to its canonical concept name if aliased, else return original stripped."""
    clean = skill_name.strip()
    norm = normalize_skill(clean)
    if norm in _NORM_ALIAS_TO_CANONICAL:
        return _NORM_ALIAS_TO_CANONICAL[norm]
    # Check if exact match in EQUIVALENCE_GROUPS keys
    for canonical in EQUIVALENCE_GROUPS:
        if clean.lower() == canonical.lower():
            return canonical
    return clean


def get_candidate_skill_evidence(
    canonical_concept: str,
    master: dict[str, Any],
) -> tuple[bool, str]:
    """Check if candidate satisfies a canonical JD concept and return evidence source.
    
    Returns (is_matched, evidence_type) where evidence_type is:
    - 'direct': found in master['skills'] lists
    - 'project': found in project tech_stack, experience bullets, or project bullets
    - '': not matched
    """
    clean_concept = canonical_concept.strip()
    norm_concept = normalize_skill(clean_concept)

    # 1. Build candidate direct skills
    direct_skills = []
    for cat, slist in master.get("skills", {}).items():
        if isinstance(slist, list):
            for s in slist:
                if str(s).strip():
                    direct_skills.append(str(s).strip())

    norm_direct_set = {normalize_skill(s) for s in direct_skills}

    # Aliases to check for this concept
    aliases = EQUIVALENCE_GROUPS.get(clean_concept, [clean_concept])
    norm_aliases = {normalize_skill(a) for a in aliases}
    norm_aliases.add(norm_concept)

    # Direct match check via equivalence
    if norm_aliases & norm_direct_set:
        return True, "direct"

    # Direct match check via directional subsumption (e.g. JD asks SQL, candidate has MySQL)
    if clean_concept in SKILL_SUBSUMPTIONS:
        subsumed_skills = SKILL_SUBSUMPTIONS[clean_concept]
        norm_subsumed = {normalize_skill(s) for s in subsumed_skills}
        if norm_subsumed & norm_direct_set:
            return True, "direct"

    # 2. Build candidate project tech_stack
    project_tech = []
    for proj in master.get("projects", []):
        for t in proj.get("tech_stack", []):
            if str(t).strip():
                project_tech.append(str(t).strip())

    norm_project_tech = {normalize_skill(t) for t in project_tech}

    if norm_aliases & norm_project_tech:
        return True, "project"

    if clean_concept in SKILL_SUBSUMPTIONS:
        subsumed_skills = SKILL_SUBSUMPTIONS[clean_concept]
        norm_subsumed = {normalize_skill(s) for s in subsumed_skills}
        if norm_subsumed & norm_project_tech:
            return True, "project"

    # 3. Check special role matchers (e.g. Full Stack Development) against experience/project roles
    if clean_concept in SPECIAL_ROLE_MATCHERS:
        role_chunks = []
        for exp in master.get("experience", []):
            role_chunks.append(str(exp.get("role", "")))
        for proj in master.get("projects", []):
            role_chunks.append(str(proj.get("role", "")))
        combined_roles = " ".join(role_chunks)
        for keyword in SPECIAL_ROLE_MATCHERS[clean_concept]:
            pattern = r"\b" + re.escape(keyword) + r"\b"
            if re.search(pattern, combined_roles, re.IGNORECASE):
                return True, "project"

    return False, ""
