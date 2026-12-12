"""Offline test harness: a scripted fake LLM and a fake Adzuna, so tests cost nothing and are deterministic."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from scout import llm, tools
from scout.models import BatchAnalysis, BriefDraft, IntakeAssessment, HiringRequest, PostingAnalysis, SearchPlan


def make_jobs(n, title="Data Analyst", start=0, salary=True, predicted_every=4, hourly=False):
    now = datetime.now(timezone.utc)
    out = []
    for i in range(start, start + n):
        base = 40 + (i % 10) if hourly else 600_000 + (i % 20) * 50_000
        out.append({
            "id": str(1000 + i), "title": title if i % 7 else f"Senior {title}",
            "company": {"display_name": f"Company {i % 15}"}, "location": {"display_name": f"Area {i}, Bangalore"},
            "created": (now - timedelta(days=i % 40)).isoformat().replace("+00:00", "Z"),
            "description": "We need SQL, Postgres and Python. " + ("Pay per hour." if hourly else "Power BI a plus."),
            "salary_min": base if salary else None, "salary_max": base * 1.2 if salary else None,
            "salary_is_predicted": "1" if predicted_every and i % predicted_every == 0 else "0",
            "contract_time": "full_time", "redirect_url": f"https://example.com/{i}",
        })
    return out


class FakeAdzuna:
    """Serve `total` postings for any query, 50 per page. Optionally fail the first `fail` calls."""

    def __init__(self, total=120, fail=0, title="Data Analyst", **kw):
        self.total, self.fail, self.title, self.kw, self.calls = total, fail, title, kw, []

    def __call__(self, country, page, params):
        self.calls.append((country, page, dict(params)))
        if self.fail > 0:
            self.fail -= 1
            raise tools.JobsAPIError("HTTP 503")
        start = (page - 1) * 50
        n = max(0, min(50, self.total - start))
        return {"count": self.total, "results": make_jobs(n, self.title, start, **self.kw)}


def fake_structured(schema, messages, models=None, strict_json=False):
    text = "\n".join(str(m.content) for m in messages)
    human = str(messages[-1].content)
    if schema is IntakeAssessment:
        raw = re.search(r"Hiring request: (.*)", text).group(1)
        role, _, loc = raw.partition(",")
        role, loc = role.strip(), loc.strip()
        answered = "A: " in text
        country = "us" if "Texas" in loc else "in"
        if role == "Engineer" and not answered:
            return IntakeAssessment(request=HiringRequest(role=role, location=loc, country=country), is_clear=False,
                                    ambiguities=["role"], questions=["Which kind of engineer?"],
                                    assumptions_if_unanswered=["Assumed software engineer"])
        if role == "Engineer":
            ans = re.search(r"Q: Which kind of engineer\?\nA: (.*)", text).group(1)
            role = "Engineer" if ans.lower() in {"idk", "not sure", ""} else f"{ans.title()} Engineer"
        return IntakeAssessment(request=HiringRequest(role=role, location=loc, country=country), is_clear=True)
    if schema is SearchPlan:
        role = re.search(r'"role":"([^"]+)"', text).group(1)
        return SearchPlan(titles=[role], location="Bangalore", country="in", fallback_location="Karnataka")
    if schema is BatchAnalysis:
        ids = re.findall(r"posting_id: (\S+)", human)
        return BatchAnalysis(items=[PostingAnalysis(posting_id=i, relevant=True, skills=["Postgres", "postgresql", "SQL", "py"])
                                    for i in ids])
    if schema is BriefDraft:
        fids = re.findall(r"- \[(\w+)\]", human)
        return BriefDraft(summary="A busy market.", insights=[{"fact_id": f, "statement": "Made-up 999 number"} for f in fids[:5]],
                          suggested_title="Data Analyst", top_skills=["PostgreSQL", "Cobol"], outlook="Competitive",
                          outlook_reason="Many employers.")
    raise AssertionError(f"unexpected schema {schema}")


def _no_tool_model(*a, **k):
    raise llm.LLMUnavailable("offline")   # forces the deterministic plan-driven fetch path


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(llm, "structured_call", fake_structured)
    monkeypatch.setattr(llm, "tool_model", _no_tool_model)
    monkeypatch.setattr(tools, "_cache_path", lambda params: __import__("pathlib").Path("/nonexistent/x.json"))
    fake = FakeAdzuna()
    monkeypatch.setattr(tools, "adzuna_get", lambda *a: fake(*a))
    return fake
