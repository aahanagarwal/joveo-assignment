"""End-to-end graph tests with the fake LLM + fake Adzuna (see conftest)."""
from langgraph.types import Command

from scout import tools
from scout.graph import RUN_CONFIG, build_graph
from tests.conftest import FakeAdzuna


def run(app, inp, tid, resumes=()):
    cfg = {"configurable": {"thread_id": tid}, **RUN_CONFIG}
    out = app.invoke(inp, cfg)
    interrupts = []
    for r in resumes:
        interrupts.append(out["__interrupt__"][0].value)
        out = app.invoke(Command(resume=r), cfg)
    return out, interrupts, cfg


def test_clear_request_goes_straight_through(offline):
    app = build_graph()
    out, _, cfg = run(app, {"raw_request": "Data Analyst, Bangalore", "auto_approve": True}, "t1")
    assert "__interrupt__" not in out
    b = out["brief"]
    assert b.run_notes.questions == []
    assert b.stats["relevant_postings"] == 120
    skills = {s["skill"]: s["postings"] for s in b.stats["skills"]}
    assert skills["PostgreSQL"] == 120 and "Postgres" not in skills        # merged + once per posting
    assert all(i.confidence in {"High", "Medium", "Low"} and i.postings > 0 for i in b.insights)
    assert not any("999" in i.text for i in b.insights)                     # invented numbers replaced by fact text
    assert "Cobol" not in b.recommendations.top_skills                      # skills must exist in data
    assert b.stats["salary"]["excluded_predicted"] == 30
    assert out["brief_markdown"].startswith("# Talent market brief")
    assert b.stats["market_total"]["total"] == 120 and any(i.fact_id == "market" for i in b.insights)


def test_ambiguous_request_pauses_and_resumes(offline):
    app = build_graph()
    cfg = {"configurable": {"thread_id": "t2"}, **RUN_CONFIG}
    out = app.invoke({"raw_request": "Engineer, Texas", "auto_approve": True}, cfg)
    payload = out["__interrupt__"][0].value
    assert payload["type"] == "clarify" and 1 <= len(payload["questions"]) <= 3
    assert app.get_state(cfg).next == ("clarify",)                          # paused on the same thread
    out = app.invoke(Command(resume={"answers": ["software", "Austin"]}), cfg)
    b = out["brief"]
    assert b.role == "Software Engineer"
    assert b.run_notes.questions[0].answer == "software"


def test_vague_answer_does_not_loop_forever(offline):
    app = build_graph()
    out, ints, _ = run(app, {"raw_request": "Engineer, Texas", "auto_approve": True}, "t3", resumes=[["idk", "idk"]])
    assert "brief" in out and len(ints) == 1


def test_plan_review_edit(offline):
    app = build_graph()
    out, ints, _ = run(app, {"raw_request": "Data Analyst, Bangalore"}, "t4",
                       resumes=[{"action": "edit", "plan": {"titles": ["Data Analyst", "BI Analyst"], "max_days_old": 14}}])
    assert ints[0]["type"] == "review_plan"
    assert out["brief"].run_notes.search_plan.titles == ["Data Analyst", "BI Analyst"]
    assert any(c[2]["what"] == "BI Analyst" for c in offline.calls)


def test_invalid_plan_edit_is_ignored(offline):
    app = build_graph()
    out, _, _ = run(app, {"raw_request": "Data Analyst, Bangalore"}, "t5",
                    resumes=[{"action": "edit", "plan": {"titles": [], "max_days_old": 9999}}])
    assert any("invalid plan edit" in e for e in out["brief"].run_notes.errors)


def test_few_postings_broadens_twice_then_continues(offline, monkeypatch):
    fake = FakeAdzuna(total=5)
    monkeypatch.setattr(tools, "adzuna_get", lambda *a: fake(*a))
    out, _, _ = run(build_graph(), {"raw_request": "Data Analyst, Bangalore", "auto_approve": True}, "t6")
    b = out["brief"]
    assert b.run_notes.search_retries == 2
    assert any("directional" in a for a in b.run_notes.assumptions)
    assert {c[2].get("where") for c in fake.calls} >= {"Bangalore", "Karnataka"}
    assert all(i.confidence == "Low" for i in b.insights)


def test_zero_postings_still_returns_valid_brief(offline, monkeypatch):
    fake = FakeAdzuna(total=0)
    monkeypatch.setattr(tools, "adzuna_get", lambda *a: fake(*a))
    out, _, _ = run(build_graph(), {"raw_request": "Data Analyst, Bangalore", "auto_approve": True}, "t7")
    assert out["brief"].stats["relevant_postings"] == 0 and out["brief"].hiring_outlook.label == "Hard to fill"


def test_more_than_200_postings_are_batched(offline, monkeypatch):
    fake = FakeAdzuna(total=400)
    monkeypatch.setattr(tools, "adzuna_get", lambda *a: fake(*a))
    from scout import config
    monkeypatch.setattr(config, "MAX_TOOL_CALLS_PER_ROUND", 8)
    app = build_graph()
    out, _, _ = run(app, {"raw_request": "Data Analyst, Bangalore", "auto_approve": True}, "t8")
    batches = [t for t in out["trace"] if t.startswith("Analysed batch")]
    assert len(batches) == 10  # fallback fetches target (150) -> 10 batches of 15


def test_api_errors_are_reported_not_fatal(offline, monkeypatch):
    fake = FakeAdzuna(total=0, fail=99)
    monkeypatch.setattr(tools, "adzuna_get", lambda *a: fake(*a))
    out, _, _ = run(build_graph(), {"raw_request": "Data Analyst, Bangalore", "auto_approve": True}, "t9")
    assert any("Jobs API" in e for e in out["brief"].run_notes.errors)


def test_preferences_remembered_across_runs(offline):
    from langgraph.store.memory import InMemoryStore
    store = InMemoryStore()
    app = build_graph(store=store)
    store.put(("prefs", "u1"), "defaults", {"currency": "USD"})
    out, _, _ = run(app, {"raw_request": "Data Analyst, Bangalore", "auto_approve": True, "user_id": "u1"}, "t10")
    assert out["brief"].recommendations.salary_band.currency == "USD"
    assert any("remembered" in a for a in out["brief"].run_notes.assumptions)
    assert store.get(("prefs", "u1"), "defaults").value["recent"][0] == "Data Analyst, Bangalore"


def test_pause_survives_process_restart_with_sqlite(offline, tmp_path):
    from scout.graph import build_persistent_graph
    db = str(tmp_path / "s.db")
    app, _ = build_persistent_graph(db)
    cfg = {"configurable": {"thread_id": "t11"}, **RUN_CONFIG}
    assert "__interrupt__" in app.invoke({"raw_request": "Engineer, Texas", "auto_approve": True}, cfg)
    app2, _ = build_persistent_graph(db)          # fresh graph object = "restarted server"
    out = app2.invoke(Command(resume=["software", "whole state"]), cfg)
    assert out["brief"].role == "Software Engineer"
