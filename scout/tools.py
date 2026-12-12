"""The jobs API (Adzuna) exposed as a LangChain tool.

The tool returns a short text summary to the model (so it can decide whether to fetch more pages)
and the parsed postings as the ToolMessage artifact (so the graph state gets clean data without
the model ever copying numbers).
"""
from __future__ import annotations

import hashlib
import json
import os
import time

import httpx
from langchain_core.tools import tool

from scout import config
from scout.models import Posting

ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
CACHE_TTL = 24 * 3600


class JobsAPIError(RuntimeError):
    pass


def _cache_path(params: dict):
    key = hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()
    return config.CACHE_DIR / f"{key}.json"


def adzuna_get(country: str, page: int, params: dict) -> dict:
    """GET with disk cache, timeout and exponential backoff on 429 / 5xx / network errors."""
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        raise JobsAPIError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set")
    cache_key = {"country": country, "page": page, **params}
    path = _cache_path(cache_key)
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL:
        return json.loads(path.read_text())

    url = ADZUNA_URL.format(country=country, page=page)
    query = {"app_id": app_id, "app_key": app_key, "content-type": "application/json", **params}
    last = ""
    for attempt in range(4):
        try:
            r = httpx.get(url, params=query, timeout=10)
            if r.status_code == 200:
                data = r.json()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data))
                return data
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}"
                wait = float(r.headers.get("Retry-After", 2 ** attempt))
                time.sleep(min(wait, 10))
                continue
            raise JobsAPIError(f"HTTP {r.status_code}: {r.text[:120]}")  # 4xx: bad key / bad country, no retry
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last = type(e).__name__
            time.sleep(2 ** attempt)
    raise JobsAPIError(f"gave up after retries ({last})")


def parse_results(data: dict, query: str) -> list[Posting]:
    out = []
    for j in data.get("results", []):
        out.append(Posting(
            id=str(j.get("id")),
            title=(j.get("title") or "").strip(),
            company=((j.get("company") or {}).get("display_name") or "Unknown").strip(),
            location=((j.get("location") or {}).get("display_name") or "").strip(),
            created=j.get("created") or "",
            description=(j.get("description") or "").strip(),
            salary_min=j.get("salary_min"),
            salary_max=j.get("salary_max"),
            salary_is_predicted=str(j.get("salary_is_predicted", "0")) == "1",
            contract_time=j.get("contract_time"),
            contract_type=j.get("contract_type"),
            url=j.get("redirect_url") or "",
            query=query,
        ))
    return out


@tool(response_format="content_and_artifact")
def search_jobs(what: str, where: str, country: str, page: int = 1, max_days_old: int = 30):
    """Search live job postings on Adzuna.

    Args:
        what: job title keywords, e.g. "data analyst"
        where: city or region, e.g. "Bangalore"; "" searches the whole country
        country: Adzuna country code, e.g. "in", "us", "gb"
        page: results page, 1-based, 50 postings per page
        max_days_old: only postings newer than this many days
    """
    params = {"what": what, "results_per_page": 50, "max_days_old": max_days_old, "sort_by": "relevance"}  # date order would bias recency stats
    if where:
        params["where"] = where
    try:
        data = adzuna_get(country, page, params)
    except JobsAPIError as e:
        return f"ERROR: {e}. Try fewer pages or a different query.", []
    postings = parse_results(data, what)
    total = data.get("count", 0)
    more = page * 50 < total
    return (f"'{what}' in '{where or country}', page {page}: {len(postings)} postings "
            f"(total matching: {total}; more pages available: {more})"), [p.model_dump() for p in postings]
