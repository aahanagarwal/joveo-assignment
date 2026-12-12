"""Skill canonicalisation: merge spelling variants and count each skill once per posting."""
from __future__ import annotations

import re
from collections import Counter

# variant (normalised) -> canonical display name
ALIASES = {
    "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "psql": "PostgreSQL",
    "js": "JavaScript", "javascript": "JavaScript", "ecmascript": "JavaScript",
    "ts": "TypeScript", "typescript": "TypeScript",
    "reactjs": "React", "react": "React", "react.js": "React",
    "nodejs": "Node.js", "node": "Node.js", "node.js": "Node.js",
    "py": "Python", "python": "Python", "python3": "Python",
    "ms excel": "Excel", "microsoft excel": "Excel", "excel": "Excel", "advanced excel": "Excel",
    "power bi": "Power BI", "powerbi": "Power BI", "ms power bi": "Power BI",
    "tableau": "Tableau", "sql": "SQL", "mysql": "MySQL", "ms sql": "SQL Server", "mssql": "SQL Server",
    "sql server": "SQL Server", "t-sql": "SQL Server", "tsql": "SQL Server",
    "aws": "AWS", "amazon web services": "AWS", "gcp": "GCP", "google cloud": "GCP",
    "google cloud platform": "GCP", "azure": "Azure", "microsoft azure": "Azure",
    "k8s": "Kubernetes", "kubernetes": "Kubernetes", "docker": "Docker",
    "ml": "Machine Learning", "machine learning": "Machine Learning",
    "ai": "AI", "artificial intelligence": "AI", "genai": "Generative AI", "generative ai": "Generative AI",
    "llm": "LLMs", "llms": "LLMs", "large language models": "LLMs",
    "nlp": "NLP", "natural language processing": "NLP",
    "ci/cd": "CI/CD", "cicd": "CI/CD", "ci cd": "CI/CD",
    "golang": "Go", "go": "Go", "c#": "C#", "csharp": "C#", "c sharp": "C#", "c++": "C++", "cpp": "C++",
    ".net": ".NET", "dotnet": ".NET", "asp.net": ".NET",
    "autocad": "AutoCAD", "auto cad": "AutoCAD", "solidworks": "SolidWorks", "solid works": "SolidWorks",
    "matlab": "MATLAB", "r": "R", "r programming": "R", "pandas": "pandas", "numpy": "NumPy",
    "scikit-learn": "scikit-learn", "sklearn": "scikit-learn", "spark": "Spark", "apache spark": "Spark",
    "pyspark": "PySpark", "git": "Git", "github": "GitHub", "jira": "Jira", "agile": "Agile", "scrum": "Scrum",
    "communication": "Communication", "communication skills": "Communication",
    "stakeholder management": "Stakeholder management", "data visualisation": "Data visualization",
    "data visualization": "Data visualization", "statistics": "Statistics", "statistical analysis": "Statistics",
    "etl": "ETL", "java": "Java", "kotlin": "Kotlin", "swift": "Swift", "rest": "REST APIs",
    "rest api": "REST APIs", "rest apis": "REST APIs", "restful apis": "REST APIs", "graphql": "GraphQL",
    "linux": "Linux", "terraform": "Terraform", "snowflake": "Snowflake", "dbt": "dbt", "airflow": "Airflow",
    "apache airflow": "Airflow", "looker": "Looker", "salesforce": "Salesforce", "sap": "SAP",
}
# Restatements of the job itself, not skills an employer screens for.
GENERIC = {"data analysis", "data analytics", "analytics", "analysis", "data", "reporting", "engineering", "software",
           "development", "software development", "programming", "coding", "it", "technology", "business", "research",
           "management", "problem solving", "teamwork", "analytical skills", "attention to detail", "hard working"}
_PUNCT = re.compile(r"[\s_]+")


def normalise(skill: str) -> str:
    return _PUNCT.sub(" ", skill.strip().lower()).strip(" .,;:-")


def canonical(skill: str) -> str | None:
    n = normalise(skill)
    if not n or len(n) > 40 or n in GENERIC:
        return None
    if n in ALIASES:
        return ALIASES[n]
    compact = n.replace(" ", "").replace("-", "")
    if compact in ALIASES:
        return ALIASES[compact]
    # unknown skill: keep it, title-cased only if it was all lower case
    s = skill.strip()
    return s[:1].upper() + s[1:] if s.islower() else s


def count_skills(skills_per_posting: dict[str, list[str]]) -> Counter:
    """posting_id -> raw skills. Each canonical skill counts at most once per posting."""
    counts: Counter = Counter()
    for raw in skills_per_posting.values():
        counts.update({c for c in (canonical(s) for s in raw) if c})
    return counts


# Fallback when every LLM in the chain fails for a batch: plain lexicon match on the text.
_LEXICON = sorted(set(ALIASES) - {"r", "go", "ts", "js", "py", "ai", "ml", "node", "rest"}, key=len, reverse=True)
_LEX_RX = [(k, re.compile(rf"(?<![\w+#.]){re.escape(k)}(?![\w+#])", re.I)) for k in _LEXICON]


def lexicon_skills(text: str) -> list[str]:
    return sorted({ALIASES[k] for k, rx in _LEX_RX if rx.search(text or "")})
