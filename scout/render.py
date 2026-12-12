from scout.models import MarketBrief
from scout.stats import fmt_money


def to_markdown(b: MarketBrief) -> str:
    r, o, n = b.recommendations, b.hiring_outlook, b.run_notes
    band = r.salary_band
    L = [f"# Talent market brief: {b.role}, {b.location}", "",
         f"**Hiring outlook: {o.label}** — {o.reason}", "", "## Summary", "", b.summary, "", "## Insights", "",
         "| Insight | Confidence | Postings |", "|---|---|---|"]
    L += [f"| {i.text} | {i.confidence} | {i.postings} |" for i in b.insights] or ["| No insights (no postings) | Low | 0 |"]
    L += ["", "## Recommendations", "", f"- **Job title:** {r.job_title}"]
    if band.low is not None:
        L.append(f"- **Salary band (annual, {band.currency}):** {fmt_money(band.low, band.currency)} – "
                 f"{fmt_money(band.high, band.currency)} (median {fmt_money(band.median, band.currency)}; {band.note})")
    else:
        L.append(f"- **Salary band:** not enough data — {band.note}")
    L += [f"- **Lead the JD with:** {', '.join(r.top_skills) or 'n/a'}", ""]

    s = b.stats
    if s.get("skills"):
        L += ["## Top skills (counted once per posting)", "", "| Skill | Postings | Share |", "|---|---|---|"]
        L += [f"| {x['skill']} | {x['postings']} | {x['pct']}% |" for x in s["skills"][:10]] + [""]
    if s.get("top_employers"):
        L += ["## Top hiring employers", ""] + [f"- {e['name']} ({e['postings']})" for e in s["top_employers"]] + [""]

    L += ["## Run notes", "", f"- Postings fetched: {n.postings_fetched}; relevant: {s.get('relevant_postings', 0)}; "
                              f"analysed by LLM: {n.postings_analysed}; search retries: {n.search_retries}"]
    if n.search_plan:
        p = n.search_plan
        L.append(f"- Final search: {', '.join(p.titles)} in '{p.location or p.country}', last {p.max_days_old} days")
    if n.questions:
        L += ["- Clarifying questions:"] + [f"  - Q: {q.question}  \n    A: {q.answer}" for q in n.questions]
    else:
        L.append("- Clarifying questions: none (request was clear)")
    L += ["- Assumptions:"] + ([f"  - {a}" for a in n.assumptions] or ["  - none"])
    if n.errors:
        L += ["- Errors handled:"] + [f"  - {e}" for e in n.errors]
    L += [f"- Source: {n.data_source}; generated {n.generated_at}", "",
          "_Confidence: High = 30+ postings with consistent data; Medium = 10–29 postings or mixed data; Low = fewer than 10._"]
    return "\n".join(L) + "\n"
