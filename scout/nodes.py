"""Graph nodes. Each takes the state and returns only the fields it changes."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.store.base import BaseStore
from langgraph.types import interrupt
from pydantic import ValidationError

from scout import config, llm, prompts
from scout.models import (QA, BatchAnalysis, BriefDraft, HiringOutlook, HiringRequest, Insight, IntakeAssessment,
                          MarketBrief, Posting, PostingAnalysis, Recommendations, RunNotes, SalaryBand, SearchPlan)
from scout.render import to_markdown
from scout.skills import lexicon_skills
from scout.state import BatchInput, ScoutState
from scout.stats import compute, numbers_in
from scout.tools import search_jobs

GENERIC_ROLES = {"engineer", "manager", "analyst", "consultant", "designer", "specialist", "associate", "executive",
                 "officer", "technician", "assistant", "lead", "architect", "scientist", "administrator", "coordinator"}
US_STATES = {"alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware", "florida",
             "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
             "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska",
             "nevada", "new hampshire", "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio",
             "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota", "tennessee",
             "texas", "utah", "vermont", "virginia", "washington", "west virginia", "wisconsin", "wyoming"}
VAGUE_ANSWERS = {"", "idk", "i don't know", "dont know", "don't know", "not sure", "any", "anything", "whatever",
                 "doesn't matter", "no idea", "either", "both", "(no answer)", "?", "na", "n/a"}
SENIORITY_WORDS = {"senior", "sr", "junior", "jr", "lead", "principal", "staff", "intern", "ii", "iii", "head", "chief"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _uid(state: ScoutState) -> str:
    return state.get("user_id") or "default"


# ---------------------------------------------------------------- long-term memory
def load_prefs(state: ScoutState, *, store: BaseStore) -> dict:
    item = store.get(("prefs", _uid(state)), "defaults")
    prefs = item.value if item else {}
    note = f"Loaded preferences: {prefs}" if prefs else "No saved preferences for this user"
    return {"prefs": prefs, "trace": [note], "clarify_rounds": 0, "qa_log": [], "fetch_retries": 0, "postings": [], "fetched_total": 0, "market": {}}


def save_prefs(state: ScoutState, *, store: BaseStore) -> dict:
    req: HiringRequest = state["request"]
    prefs = dict(state.get("prefs") or {})
    if req.currency:                                   # only remember what the user actually chose
        prefs["currency"] = req.currency
    recent = [r for r in prefs.get("recent", []) if r != f"{req.role}, {req.location}"]
    prefs["recent"] = ([f"{req.role}, {req.location}"] + recent)[:5]
    store.put(("prefs", _uid(state)), "defaults", prefs)
    return {"prefs": prefs, "trace": [f"Saved preferences (currency={prefs.get('currency')})"]}


# ---------------------------------------------------------------- intake + HITL #1
def _rule_ambiguities(req: HiringRequest, asked: list[str]) -> list[tuple[str, str, str]]:
    """Deterministic backstop for the classic ambiguous cases, in case the LLM calls them clear."""
    out = []
    asked_text = " ".join(asked).lower()
    role_words = re.findall(r"[a-z]+", req.role.lower())
    if len(role_words) == 1 and role_words[0] in GENERIC_ROLES and "kind" not in asked_text and "type" not in asked_text:
        out.append((f"'{req.role}' could mean several different jobs",
                    f"Which kind of {req.role.lower()} do you mean (e.g. software, civil, mechanical, data)?",
                    f"Interpreted '{req.role}' as the most common variant in postings"))
    if req.location.strip().lower() in US_STATES and "city" not in asked_text and "state" not in asked_text:
        out.append((f"'{req.location}' is a whole state",
                    f"Should I cover all of {req.location}, or one city (e.g. a major metro)?",
                    f"Searched the whole of {req.location}"))
    if not req.location.strip() and "where" not in asked_text and "location" not in asked_text:
        out.append(("No location given", "Which city or country should I search?", "Searched the whole country"))
    return out


def _looks_specific(req: HiringRequest) -> bool:
    words = re.findall(r"[a-z]+", req.role.lower())
    loc = req.location.strip().lower()
    return len(words) >= 2 and bool(loc) and loc not in US_STATES and not _rule_ambiguities(req, [])


def _fallback_parse(raw: str) -> HiringRequest:
    parts = [p.strip() for p in raw.split(",")]
    loc = parts[1] if len(parts) > 1 else ""
    country = "in" if loc.lower() in {"bangalore", "bengaluru", "mumbai", "delhi", "pune", "hyderabad", "chennai",
                                      "india"} else "gb" if loc.lower() in {"london", "uk"} else "us"
    return HiringRequest(role=parts[0] or raw, location=loc, country=country, raw_text=raw)


def intake(state: ScoutState) -> dict:
    raw = state["raw_request"]
    rounds = state.get("clarify_rounds", 0)
    qa = state.get("qa_log", [])
    prefs = state.get("prefs") or {}
    qa_text = "\n".join(f"Q: {x.question}\nA: {x.answer}" for x in qa) or "(none)"
    msgs = [SystemMessage(prompts.INTAKE),
            HumanMessage(f"Hiring request: {raw}\nClarification round so far: {rounds}\nPrevious Q&A:\n{qa_text}")]
    errors, assumptions = [], []
    try:
        a: IntakeAssessment = llm.structured_call(IntakeAssessment, msgs)
    except llm.LLMUnavailable as e:
        errors.append(f"Intake LLM unavailable, used a simple parser: {e}")
        a = IntakeAssessment(request=_fallback_parse(raw), is_clear=True)
    req = a.request.model_copy(update={"raw_text": raw})
    if not req.country:
        req.country = "us"
        assumptions.append("Country not detected; defaulted to the US")
    if not req.currency and prefs.get("currency"):
        req.currency = prefs["currency"]
        assumptions.append(f"Reporting pay in {req.currency} (remembered from a previous run)")

    questions, fallbacks = list(a.questions), list(a.assumptions_if_unanswered)
    is_clear = a.is_clear and not questions
    if not is_clear and rounds == 0 and _looks_specific(req):
        # Guard against over-asking: a qualified role in a named city/region is searchable as is.
        assumptions += [f"Treated '{req.role}, {req.location}' as specific; skipped the model's optional questions"] if questions else []
        questions, is_clear = [], True
    if rounds == 0:
        for _, q, fb in _rule_ambiguities(req, [x.question for x in qa] + questions):
            if len(questions) < 3:
                questions.append(q); fallbacks.append(fb); is_clear = False

    latest = qa[-len(state.get("pending_questions") or []):] if qa else []
    all_vague = bool(latest) and all(x.answer.strip().lower() in VAGUE_ANSWERS for x in latest)
    if not is_clear and (rounds >= config.MAX_CLARIFY_ROUNDS or (all_vague and rounds >= 1 and not questions)):
        is_clear = True
    if not is_clear and not questions:                 # LLM said unclear but asked nothing: don't stall
        is_clear = True
    if is_clear and rounds > 0:
        # answers were vague or we hit the cap: make the remaining interpretations explicit
        pending = state.get("pending_assumptions") or []
        if all_vague or rounds >= config.MAX_CLARIFY_ROUNDS:
            assumptions += pending + fallbacks
    note = (f"Request parsed: role='{req.role}', location='{req.location or 'n/a'}' ({req.country}), "
            f"seniority={req.seniority}. " + ("Clear, no questions needed." if is_clear else f"Ambiguous: {len(questions[:3])} question(s)."))
    return {"request": req, "is_clear": is_clear, "pending_questions": questions[:3] if not is_clear else [],
            "pending_assumptions": fallbacks, "assumptions": assumptions, "errors": errors, "trace": [note]}


def route_after_intake(state: ScoutState) -> str:
    return "plan" if state["is_clear"] else "clarify"


def clarify(state: ScoutState) -> dict:
    questions = state["pending_questions"]
    reply = interrupt({"type": "clarify", "questions": questions, "round": state.get("clarify_rounds", 0) + 1})
    # Accept {"answers": [...]}, a list, or one string (CLI/UI/API all resume through here)
    if isinstance(reply, dict):
        reply = reply.get("answers", reply.get("answer", ""))
    answers = reply if isinstance(reply, list) else [str(reply)]
    new = [QA(question=q, answer=(str(answers[i]).strip() if i < len(answers) else "") or "(no answer)")
           for i, q in enumerate(questions)]
    return {"qa_log": state.get("qa_log", []) + new, "clarify_rounds": state.get("clarify_rounds", 0) + 1,
            "trace": [f"User answered: " + "; ".join(f"{x.answer}" for x in new)]}


# ---------------------------------------------------------------- plan + HITL #2
def plan(state: ScoutState) -> dict:
    req: HiringRequest = state["request"]
    qa = "\n".join(f"Q: {x.question} A: {x.answer}" for x in state.get("qa_log", []))
    msgs = [SystemMessage(prompts.PLAN),
            HumanMessage(f"Request: {req.model_dump_json()}\nClarifications:\n{qa or '(none)'}")]
    errors = []
    try:
        p: SearchPlan = llm.structured_call(SearchPlan, msgs)
    except llm.LLMUnavailable as e:
        errors.append(f"Planner LLM unavailable, used the raw role as the only title: {e}")
        p = SearchPlan(titles=[req.role], location=req.location, country=req.country)
    titles = list(dict.fromkeys(t.strip() for t in p.titles if t.strip()))   # models sometimes repeat a title
    p = p.model_copy(update={"titles": titles, "country": req.country,
                             "target_postings": min(p.target_postings, config.MAX_ANALYSED)})
    return {"plan": p, "errors": errors,
            "trace": [f"Search plan: {', '.join(p.titles)} in '{p.location or p.country}', last {p.max_days_old} days"]}


def review_plan(state: ScoutState) -> dict:
    p: SearchPlan = state["plan"]
    base = {"round_start": len(state.get("messages", [])), "tool_calls_this_round": 0}
    if state.get("auto_approve"):
        return {**base, "trace": ["Plan auto-approved"]}
    reply = interrupt({"type": "review_plan", "plan": p.model_dump()})
    if isinstance(reply, dict) and reply.get("action") == "edit" and isinstance(reply.get("plan"), dict):
        try:
            edited = SearchPlan(**{**p.model_dump(), **reply["plan"], "country": p.country})
            return {**base, "plan": edited, "assumptions": [f"User edited the search plan: titles={edited.titles}, "
                                                            f"location='{edited.location}', {edited.max_days_old} days"],
                    "trace": ["Plan edited by user"]}
        except ValidationError as e:
            return {**base, "errors": [f"Ignored invalid plan edit: {e.errors()[0]['msg']}"],
                    "trace": ["Plan edit was invalid; kept the original plan"]}
    return {**base, "trace": ["Plan approved by user"]}


# ---------------------------------------------------------------- fetch loop (tool calling)
def _plan_tool_calls(p: SearchPlan) -> list[dict]:
    """Deterministic version of what the agent would do: enough pages per title to reach the target."""
    pages = max(1, -(-p.target_postings // (50 * len(p.titles))))
    calls = [{"name": "search_jobs", "id": f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call",
              "args": {"what": t, "where": p.location, "country": p.country, "page": pg, "max_days_old": p.max_days_old}}
             for t in p.titles for pg in range(1, pages + 1)]
    return calls[:config.MAX_TOOL_CALLS_PER_ROUND]


def fetch_agent(state: ScoutState) -> dict:
    p: SearchPlan = state["plan"]
    start = state.get("round_start", 0)
    history = state.get("messages", [])[start:]
    used = state.get("tool_calls_this_round", 0)
    seed = [] if history else [HumanMessage(f"Collect postings for round {state.get('fetch_retries', 0) + 1}.")]
    if used >= config.MAX_TOOL_CALLS_PER_ROUND:
        return {"messages": seed + [AIMessage("Tool budget for this round reached.")]}
    sys = SystemMessage(prompts.FETCH.format(plan=p.model_dump_json(), target=p.target_postings, country=p.country,
                                             where=p.location, days=p.max_days_old, have=len(state.get("postings", []))))
    errors = []
    try:
        ai = llm.tool_model([search_jobs]).invoke([sys] + history + seed)
    except Exception as e:
        # Model unavailable: run the plan deterministically once, so the graph still gets data.
        errors.append(f"Fetch agent LLM failed ({type(e).__name__}); ran the plan's searches directly")
        ai = AIMessage("", tool_calls=_plan_tool_calls(p) if used == 0 else [])
    remaining = config.MAX_TOOL_CALLS_PER_ROUND - used
    if len(ai.tool_calls) > remaining:
        ai = AIMessage(ai.content, tool_calls=ai.tool_calls[:remaining])
    calls = ", ".join(f"{c['args'].get('what')} p{c['args'].get('page', 1)}" for c in ai.tool_calls)
    return {"messages": seed + [ai], "tool_calls_this_round": used + len(ai.tool_calls), "errors": errors,
            "trace": [f"Agent called search_jobs: {calls}" if calls else "Agent finished searching"]}


def route_tools(state: ScoutState) -> str:
    last = state["messages"][-1]
    return "tools" if isinstance(last, AIMessage) and last.tool_calls else "collect"


ABBREV = {"sw": "software", "swe": "software engineer", "dev": "developer", "eng": "engineer", "engg": "engineer",
          "mgr": "manager", "rn": "registered nurse", "qa": "quality", "ml": "machine learning", "bi": "business intelligence"}


def _stems(text: str) -> set[str]:
    words = " ".join(ABBREV.get(w, w) for w in re.findall(r"[a-z0-9+#]+", text.lower())).split()
    return {w[:5] for w in words if w not in SENIORITY_WORDS and len(w) > 1}


def is_relevant_title(title: str, plan_titles: list[str]) -> bool:
    """Cheap pre-filter: drop titles sharing no word with any search title. The LLM makes the final call per posting."""
    got = _stems(title)
    return any(_stems(t) & got for t in plan_titles)


def _dedupe_key(p: Posting) -> str:
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    return f"{norm(p.title)}|{norm(p.company)}|{norm(p.location.split(',')[0])}"


def collect(state: ScoutState) -> dict:
    p: SearchPlan = state["plan"]
    start = state.get("round_start", 0)
    existing = list(state.get("postings", []))
    seen_ids, seen_keys = {x.id for x in existing}, {_dedupe_key(x) for x in existing}
    raw = dups = off = 0
    errors = []
    market = dict(state.get("market") or {})
    for m in state.get("messages", [])[start:]:
        if not isinstance(m, ToolMessage):
            continue
        if str(m.content).startswith("ERROR"):
            errors.append(f"Jobs API: {str(m.content)[:140]}")
        hit = re.match(r"'(.+?)' in .*?total matching: (\d+)", str(m.content))
        if hit and int(hit.group(2)) > market.get("total", -1):
            market = {"title": hit.group(1), "total": int(hit.group(2)), "days": p.max_days_old,
                      "where": p.location or p.country.upper()}
        for d in m.artifact or []:
            raw += 1
            post = Posting(**d)
            key = _dedupe_key(post)
            if post.id in seen_ids or key in seen_keys:
                dups += 1
                continue
            seen_ids.add(post.id); seen_keys.add(key)
            if not is_relevant_title(post.title, p.titles + [state["request"].role]):
                off += 1
                continue
            existing.append(post)
    return {"postings": existing, "errors": errors, "market": market, "fetched_total": state.get("fetched_total", 0) + raw,
            "trace": [f"Collected {raw} results: {dups} duplicates, {off} off-target titles removed; "
                      f"{len(existing)} relevant postings in total"]}


def route_after_collect(state: ScoutState):
    from langgraph.types import Send
    postings = state.get("postings", [])
    if len(postings) < config.MIN_POSTINGS and state.get("fetch_retries", 0) < config.MAX_RETRIES:
        return "broaden"
    if not postings:
        return "merge"
    newest = sorted(postings, key=lambda x: x.created, reverse=True)[:config.MAX_ANALYSED]
    req = state["request"]
    return [Send("analyse_batch", {"batch": newest[i:i + config.BATCH_SIZE], "batch_index": i // config.BATCH_SIZE,
                                   "role": req.role, "country": req.country})
            for i in range(0, len(newest), config.BATCH_SIZE)]


def broaden(state: ScoutState) -> dict:
    p: SearchPlan = state["plan"]
    level = state.get("fetch_retries", 0) + 1
    have = len(state.get("postings", []))
    if level == 1:
        core = [" ".join(w for w in t.split() if w.lower() not in SENIORITY_WORDS) for t in p.titles]
        titles = list(dict.fromkeys([t for t in core + [state["request"].role] if t]))[:5]
        days = min(max(p.max_days_old * 2, 60), 180)
        new = p.model_copy(update={"titles": titles, "max_days_old": days})
        why = f"Only {have} postings; broadened titles (dropped seniority words) and window to {days} days"
    else:
        where = p.fallback_location if p.fallback_location != p.location else ""
        new = p.model_copy(update={"location": where, "max_days_old": max(p.max_days_old, 90)})
        why = f"Only {have} postings; widened location from '{p.location or p.country}' to '{where or p.country}'"
    return {"plan": new, "fetch_retries": level, "round_start": len(state.get("messages", [])),
            "tool_calls_this_round": 0, "assumptions": [f"Retry {level}: {why}"], "trace": [f"Retry {level}: {why}"]}


# ---------------------------------------------------------------- analysis (parallel via Send)
def analyse_batch(inp: BatchInput) -> dict:
    batch = inp["batch"]
    text = "\n\n".join(f"posting_id: {p.id}\ntitle: {p.title}\ncompany: {p.company}\n"
                       f"salary text: {p.salary_min}-{p.salary_max}\ndescription: {p.description[:500]}" for p in batch)
    msgs = [SystemMessage(prompts.ANALYSE.format(role=inp["role"])), HumanMessage(text)]
    errors = []
    try:
        out: BatchAnalysis = llm.structured_call(BatchAnalysis, msgs, models=config.BATCH_MODELS, strict_json=True)
        got = {a.posting_id: a for a in out.items}
    except llm.LLMUnavailable as e:
        got = {}
        errors.append(f"Batch {inp['batch_index'] + 1}: LLM unavailable, used keyword skill matching ({str(e)[:80]})")
    items, filled = [], 0
    for p in batch:   # one result per posting; anything the model skipped falls back to the lexicon
        if p.id in got:
            # union with the lexicon: the LLM finds unusual skills, the lexicon never misses a known tool it skipped
            a = got[p.id]
            items.append(a.model_copy(update={"skills": a.skills + lexicon_skills(f"{p.title} {p.description}")}))
        else:
            filled += 1
            items.append(PostingAnalysis(posting_id=p.id, relevant=True, skills=lexicon_skills(f"{p.title} {p.description}")))
    note = f"Analysed batch {inp['batch_index'] + 1} ({len(batch)} postings" + (f", {filled} via keyword fallback)" if filled else ")")
    return {"analyses": items, "errors": errors, "trace": [note]}


def merge(state: ScoutState) -> dict:
    req: HiringRequest = state["request"]
    analyses = {a.posting_id: a for a in state.get("analyses", [])}
    stats, facts = compute(state.get("postings", []), analyses, req.country, req.currency, req.seniority,
                           market=state.get("market"))
    dropped = sum(1 for a in analyses.values() if not a.relevant)
    return {"stats": stats, "facts": facts,
            "trace": [f"Merged {len(analyses)} analyses ({dropped} judged off-role); "
                      f"{stats['relevant_postings']} postings in the final sample, {len(facts)} facts computed"]}


# ---------------------------------------------------------------- brief
def _check_numbers(text: str, allowed: set[str]) -> bool:
    return numbers_in(text) <= allowed


def _template_draft(state: ScoutState) -> BriefDraft:
    facts = state["facts"]
    req: HiringRequest = state["request"]
    sig = state["stats"].get("outlook_signals", {})
    by = {f["id"]: f for f in facts}
    summary = ". ".join(by[k]["text"] for k in ("volume", "salary") if k in by) + "."
    skills = [s["skill"] for s in state["stats"].get("skills", [])[:5]]
    return BriefDraft(summary=summary, insights=[{"fact_id": f["id"], "statement": f["text"]} for f in facts[:7]],
                      suggested_title=state["plan"].titles[0] if state.get("plan") else req.role, top_skills=skills,
                      outlook=sig.get("suggested", "Competitive"), outlook_reason="; ".join(sig.get("reasons", [])))


def write_brief(state: ScoutState) -> dict:
    req: HiringRequest = state["request"]
    stats, facts = state.get("stats", {}), state.get("facts", [])
    n = stats.get("relevant_postings", 0)
    assumptions = list(dict.fromkeys(state.get("assumptions", [])))
    errors = list(dict.fromkeys(state.get("errors", [])))
    extra_assumptions = []
    if n < config.MIN_POSTINGS:
        extra_assumptions.append(f"Only {n} relevant postings after {state.get('fetch_retries', 0)} broadened "
                                 f"search(es); below the {config.MIN_POSTINGS}-posting threshold, so treat findings as directional")
    if stats.get("skills"):
        extra_assumptions.append("Skill shares come from Adzuna's 500-character description snippets, so they are "
                                 "lower bounds: skills listed later in a full ad are not seen")
    if stats.get("salary", {}).get("converted_from"):
        extra_assumptions.append(f"Pay converted from {stats['salary']['converted_from']} to {stats['currency']} "
                                 f"at a fixed approximate rate")
    sig = stats.get("outlook_signals", {"suggested": "Hard to fill", "reasons": ["no postings found"]})

    if not facts:
        draft = BriefDraft(summary=f"No relevant postings were found for {req.role} in {req.location or req.country} "
                                   f"after {state.get('fetch_retries', 0)} broadened searches, so no market figures can be given.",
                           insights=[{"fact_id": "none", "statement": "No postings found"}], suggested_title=req.role,
                           outlook="Hard to fill", outlook_reason="No live postings found; the role may be niche or titled differently")
        insights = []
    else:
        allowed = set().union(*(numbers_in(f["text"]) for f in facts))
        fact_text = "\n".join(f"- [{f['id']}] ({f['confidence']}, n={f['n']}) {f['text']}" for f in facts)
        human = (f"Role: {req.role} | Location: {req.location or req.country} | Seniority: {req.seniority}\n"
                 f"Search titles: {state['plan'].titles}\nFACTS:\n{fact_text}\n"
                 f"Rule-based outlook suggestion: {sig['suggested']} (signals: {'; '.join(sig['reasons'])})\n"
                 f"Notes: {'; '.join(assumptions + extra_assumptions) or 'none'}")
        msgs = [SystemMessage(prompts.BRIEF), HumanMessage(human)]
        draft = None
        for attempt in range(2):
            try:
                d: BriefDraft = llm.structured_call(BriefDraft, msgs)
            except llm.LLMUnavailable as e:
                errors.append(f"Brief LLM unavailable, used a template brief: {str(e)[:100]}")
                break
            if _check_numbers(d.summary, allowed):
                draft = d
                break
            msgs.append(HumanMessage("Your summary used numbers that are not in the facts. Rewrite it using only fact numbers."))
        if draft is None:
            draft = _template_draft(state)   # facts verbatim: numbers are correct by construction
        by = {f["id"]: f for f in facts}
        insights, used = [], set()
        for ins in draft.insights:
            f = by.get(ins.fact_id)
            if not f or f["id"] in used:
                continue
            used.add(f["id"])
            text = ins.statement if _check_numbers(ins.statement, numbers_in(f["text"])) else f["text"]
            insights.append(Insight(text=text, confidence=f["confidence"], postings=f["n"], fact_id=f["id"]))
        for key in ("salary", "volume", "market"):   # headline facts are always present
            if key in by and key not in used:
                f = by[key]
                insights.insert(0, Insight(text=f["text"], confidence=f["confidence"], postings=f["n"], fact_id=key))

    known = {s["skill"].lower(): s["skill"] for s in stats.get("skills", [])}
    top_skills = [known[s.lower()] for s in draft.top_skills if s.lower() in known]
    for s in stats.get("skills", []):
        if len(top_skills) >= 5:
            break
        if s["skill"] not in top_skills:
            top_skills.append(s["skill"])

    sal = stats.get("salary", {})
    k = sal.get("disclosed", 0)
    band = SalaryBand(low=sal.get("p25"), median=sal.get("median"), high=sal.get("p75"),
                      currency=stats.get("currency", req.currency or "USD"), sample_size=k,
                      note=("Middle 50% of disclosed salaries" if k >= 8 else
                            f"Only {k} disclosed salaries: directional" if k else "No disclosed salaries in the sample"))
    brief = MarketBrief(
        role=req.role, location=req.location or req.country.upper(), summary=draft.summary, insights=insights,
        recommendations=Recommendations(job_title=draft.suggested_title, salary_band=band, top_skills=top_skills),
        hiring_outlook=HiringOutlook(label=draft.outlook, reason=draft.outlook_reason, rule_suggestion=sig["suggested"]),
        run_notes=RunNotes(questions=state.get("qa_log", []), postings_fetched=state.get("fetched_total", 0),
                           postings_analysed=len({a.posting_id for a in state.get("analyses", [])}),
                           search_retries=state.get("fetch_retries", 0), search_plan=state.get("plan"),
                           assumptions=assumptions + extra_assumptions, errors=errors, generated_at=_now()),
        stats={**stats, "facts": facts},
    )
    return {"brief": brief, "brief_markdown": to_markdown(brief),
            "trace": [f"Brief written: outlook {brief.hiring_outlook.label}, {len(insights)} insights"]}
