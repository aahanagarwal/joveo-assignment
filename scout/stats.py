"""Deterministic market numbers. The LLM never computes a number; it only phrases facts built here.

Each fact carries: id, text (with the exact numbers), n (postings behind it), confidence, evidence ids.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone

from scout import config
from scout.models import Posting, PostingAnalysis
from scout.salary import annual_salary, convert, drop_outliers, quartiles
from scout.skills import canonical, count_skills

# ---- confidence thresholds (justified in README) ----
HIGH_N, MEDIUM_N = 30, 10


def volume_confidence(n: int) -> str:
    return "High" if n >= HIGH_N else "Medium" if n >= MEDIUM_N else "Low"


def salary_confidence(k: int, spread: float | None) -> str:
    """k disclosed salaries; spread = IQR / median. Wide spread means mixed evidence."""
    if k >= 20 and spread is not None and spread <= 0.6:
        return "High"
    return "Medium" if k >= 8 else "Low"


def skill_confidence(k: int, n: int) -> str:
    """k postings mention the skill out of n analysed."""
    if n >= HIGH_N and k / n >= 0.25:
        return "High"
    return "Medium" if k >= 5 else "Low"


def fmt_money(v: float | None, cur: str) -> str:
    if v is None:
        return "n/a"
    if cur == "INR":
        return f"INR {v / 1e5:.1f} lakh"
    return f"{cur} {v / 1000:,.0f}k" if v >= 10_000 else f"{cur} {v:,.0f}"


def _age_days(created: str, now: datetime) -> float | None:
    try:
        dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
        return (now - dt).total_seconds() / 86400
    except (ValueError, AttributeError):
        return None


def numbers_in(text: str) -> set[str]:
    return {m.replace(",", "") for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def compute(postings: list[Posting], analyses: dict[str, PostingAnalysis], country: str,
            want_currency: str | None, seniority: str = "any", now: datetime | None = None,
            market: dict | None = None) -> tuple[dict, list[dict]]:
    now = now or datetime.now(timezone.utc)
    local_cur = config.COUNTRY_CURRENCY.get(country, "USD")
    cur = want_currency if want_currency in config.USD_PER_UNIT and local_cur in config.USD_PER_UNIT else local_cur

    relevant = [p for p in postings if analyses.get(p.id) is None or analyses[p.id].relevant]
    if not relevant and postings:          # LLM rejected everything: keep data, flag it
        relevant = list(postings)
    n = len(relevant)
    ids = [p.id for p in relevant]
    facts: list[dict] = []

    def fact(fid, text, k, conf, evidence):
        facts.append({"id": fid, "text": text, "n": k, "confidence": conf, "evidence": evidence[:25]})

    stats: dict = {"relevant_postings": n, "fetched_postings": len(postings), "currency": cur}
    if n == 0:
        return stats, facts

    # ---- demand & volume ----
    ages = {p.id: _age_days(p.created, now) for p in relevant}
    last7 = [i for i, a in ages.items() if a is not None and a <= 7]
    last30 = [i for i, a in ages.items() if a is not None and a <= 30]
    pct7 = round(100 * len(last7) / n)
    stats["recency"] = {"last_7_days": len(last7), "last_30_days": len(last30), "pct_last_7_days": pct7}
    employers = Counter(p.company for p in relevant if p.company and p.company != "Unknown")
    top = employers.most_common(5)
    stats["distinct_employers"] = len(employers)
    stats["top_employers"] = [{"name": c, "postings": k} for c, k in top]

    if market and market.get("total"):
        t = market["total"]
        stats["market_total"] = market
        fact("market", f"Adzuna lists {t} live postings matching '{market['title']}' in {market['where']} "
                       f"from the last {market['days']} days", t, volume_confidence(t), [])
    fact("volume", f"{n} relevant postings found ({len(last30)} posted in the last 30 days)", n,
         volume_confidence(n), ids)
    fact("recency", f"{pct7}% of postings ({len(last7)} of {n}) were posted in the last 7 days", n,
         volume_confidence(n), last7)
    if top:
        top_txt = ", ".join(f"{c} ({k})" for c, k in top[:3])
        share = round(100 * sum(k for _, k in top[:3]) / n)
        fact("employers", f"{len(employers)} distinct employers are hiring; top 3: {top_txt}, together {share}% of postings",
             n, volume_confidence(n), [p.id for p in relevant if p.company in dict(top[:3])])

    # ---- compensation ----
    annual, periods, disclosed_ids, predicted = [], Counter(), [], 0
    for p in relevant:
        if p.salary_is_predicted:
            predicted += 1
        a = analyses.get(p.id)
        res = annual_salary(p, local_cur, a.pay_period if a else "unknown")
        if res:
            val = convert(res[0], local_cur, cur)
            if val:
                annual.append(val)
                periods[res[1]] += 1
                disclosed_ids.append(p.id)
    clean = drop_outliers(annual)
    disclosure_pct = round(100 * len(annual) / n)
    sal = {"currency": cur, "period": "annual", "disclosed": len(annual), "disclosure_pct": disclosure_pct,
           "excluded_predicted": predicted, "outliers_dropped": len(annual) - len(clean),
           "source_periods": dict(periods), "converted_from": local_cur if cur != local_cur else None}
    fact("disclosure", f"{disclosure_pct}% of postings ({len(annual)} of {n}) disclose pay "
                       f"({predicted} Adzuna-estimated salaries excluded)", n, volume_confidence(n), disclosed_ids)
    if clean:
        p25, med, p75 = quartiles(clean)
        spread = (p75 - p25) / med if med else None
        sal.update(p25=round(p25), median=round(med), p75=round(p75), spread=round(spread, 2) if spread else None)
        fact("salary", f"Median disclosed pay is {fmt_money(med, cur)} a year; middle 50% is "
                       f"{fmt_money(p25, cur)} to {fmt_money(p75, cur)} (from {len(clean)} postings)",
             len(clean), salary_confidence(len(clean), spread), disclosed_ids)
    stats["salary"] = sal

    # ---- skills (once per posting, variants merged) ----
    analysed = {pid: a.skills for pid, a in analyses.items() if pid in set(ids)}
    na = len(analysed)
    counts = count_skills(analysed)
    stats["postings_with_skill_data"] = na
    stats["skills"] = [{"skill": s, "postings": k, "pct": round(100 * k / na)} for s, k in counts.most_common(15)] if na else []
    for i, (s, k) in enumerate(counts.most_common(6)):
        ev = [pid for pid, sk in analysed.items() if s in {canonical(y) for y in sk}]
        fact(f"skill_{i + 1}", f"{s} is requested in {k} of {na} postings ({round(100 * k / na)}%)", k,
             skill_confidence(k, na), ev)

    # ---- work pattern ----
    ct = Counter(p.contract_time for p in relevant if p.contract_time)
    modes = Counter(a.work_mode for pid, a in analyses.items() if pid in set(ids) and a.work_mode != "any")
    stats["contract_time"], stats["work_mode"] = dict(ct), dict(modes)
    if modes:
        m, k = modes.most_common(1)[0]
        known = sum(modes.values())
        fact("work_mode", f"{m.capitalize()} is the most stated work mode: {k} of {known} postings that state one",
             known, volume_confidence(known), [])

    total = (market or {}).get("total") or 0
    stats["outlook_signals"] = outlook_signals(max(total, n), len(employers), pct7, seniority)
    return stats, facts


def outlook_signals(volume: int, distinct: int, pct7: int, seniority: str) -> dict:
    """Rule-based outlook from demand-side signals. Score >=4 Hard to fill, >=2 Competitive, else Favourable.
    volume = Adzuna's total match count for the main title (our sample is capped, the market count is not)."""
    reasons, score = [], 0
    if volume >= 500:
        score += 2; reasons.append(f"high demand ({volume} live postings)")
    elif volume >= 100:
        score += 1; reasons.append(f"moderate demand ({volume} live postings)")
    if distinct >= 30:
        score += 1; reasons.append(f"{distinct} employers competing")
    if pct7 >= 40:
        score += 1; reasons.append(f"{pct7}% posted in the last week")
    if seniority in ("senior", "lead"):
        score += 1; reasons.append("senior profile")
    label = "Hard to fill" if score >= 4 else "Competitive" if score >= 2 else "Favourable"
    return {"score": score, "suggested": label, "reasons": reasons or ["low demand signals"]}
