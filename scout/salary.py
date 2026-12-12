"""Salary normalisation: one currency, one period (annual), predicted salaries excluded."""
from __future__ import annotations

import re
import statistics

from scout import config
from scout.models import Posting

HOURS_PER_YEAR, DAYS_PER_YEAR = 2080, 260
MULT = {"annual": 1, "monthly": 12, "daily": DAYS_PER_YEAR, "hourly": HOURS_PER_YEAR}

_TEXT_PERIOD = [
    ("hourly", re.compile(r"(per|an|/)\s?(hour|hr)\b|hourly", re.I)),
    ("daily", re.compile(r"(per|a|/)\s?day\b|daily rate", re.I)),
    ("monthly", re.compile(r"(per|a|/)\s?month\b|monthly|\bp\.?m\.?\b", re.I)),
    ("annual", re.compile(r"(per|a|/)\s?(year|annum)\b|annual|\bp\.?a\.?\b|\bLPA\b", re.I)),
]
# Upper bounds (in local currency) below which a value is read as that period. Used only when text says nothing.
_MAGNITUDE = {
    "INR": [("hourly", 2_000), ("daily", 15_000), ("monthly", 350_000)],
    "default": [("hourly", 250), ("daily", 1_500), ("monthly", 20_000)],
}


def infer_period(value: float, currency: str, text: str = "", llm_period: str = "unknown") -> str:
    for period, rx in _TEXT_PERIOD:
        if rx.search(text or ""):
            return period
    if llm_period in MULT:
        return llm_period
    for period, ceiling in _MAGNITUDE.get(currency, _MAGNITUDE["default"]):
        if value < ceiling:
            return period
    return "annual"


def annual_salary(p: Posting, currency: str, llm_period: str = "unknown") -> tuple[float, str] | None:
    """Midpoint annual salary for a posting, or None if not disclosed (missing or Adzuna-predicted)."""
    if p.salary_is_predicted:
        return None
    lo, hi = p.salary_min, p.salary_max
    vals = [v for v in (lo, hi) if isinstance(v, (int, float)) and v > 0]
    if not vals:
        return None
    mid = sum(vals) / len(vals)
    period = infer_period(mid, currency, p.description, llm_period)
    return mid * MULT[period], period


def quartiles(values: list[float]) -> tuple[float, float, float]:
    if len(values) == 1:
        return values[0], values[0], values[0]
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return q1, q2, q3


def drop_outliers(values: list[float]) -> list[float]:
    """Remove values far outside the IQR (bad period guesses, typos like 1 or 99,999,999)."""
    if len(values) < 5:
        return values
    q1, _, q3 = quartiles(values)
    lo, hi = q1 / 3, q3 * 3
    return [v for v in values if lo <= v <= hi]


def convert(amount: float | None, src: str, dst: str) -> float | None:
    if amount is None or src == dst:
        return amount
    if src not in config.USD_PER_UNIT or dst not in config.USD_PER_UNIT:
        return None
    return amount * config.USD_PER_UNIT[src] / config.USD_PER_UNIT[dst]
