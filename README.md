# Talent Market Scout

A human-in-the-loop agent, built with **LangGraph** and **LangChain**, that turns a hiring request ("Data Analyst, Bangalore")
into an evidence-backed market brief: how many jobs are open, what they pay, which skills employers want, and how hard the
role will be to hire. Every number in the brief comes from live Adzuna postings and can be traced to the postings behind it.

- **Two pauses:** the agent asks 1–3 questions when a request is ambiguous, then lets you approve or edit the search plan.
- **A tool-calling fetch loop:** the model decides which titles and pages to request from the jobs API. If too few postings
  come back, it broadens the search, at most twice.
- **Parallel analysis:** postings are split into batches with LangGraph's `Send` API. The numbers (salary quartiles, pay
  disclosure, recency, employers, skill counts) are computed in Python, not by the LLM.
- **Structured output:** the brief is built from Pydantic models. Confidence tags come from fixed rules, and any LLM sentence
  that uses a number not found in the data is replaced.
- **Long-term memory:** a LangGraph `Store` remembers each user's preferred currency and recent searches across runs.
- **Runs for free:** Groq's free tier for the LLM and Adzuna's free tier for job data.

Interfaces: a web UI (FastAPI + Server-Sent Events) and a CLI.

---

## Setup

```bash
git clone <this repo> && cd talent-market-scout
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then fill in the three keys
```

| Key | Where to get it (free) |
|---|---|
| `GROQ_API_KEY` | https://console.groq.com/keys |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | https://developer.adzuna.com/signup |

## Run

**Web UI**
```bash
uvicorn api.server:app --port 8000
# open http://localhost:8000
```

**CLI**
```bash
python -m scout.cli "Data Analyst, Bangalore"                       # interactive (asks, then plan review)
python -m scout.cli "Engineer, Texas" --out runs/engineer_texas     # writes brief.json, brief.md, transcript.md
python -m scout.cli "Engineer, Texas" --answers "software|Austin" --auto-approve   # scripted
```

**Tests** run offline: a fake LLM and a fake Adzuna, so no keys are needed and nothing is billed.
```bash
pytest -q
python -m tests.fake_server     # the web UI on :8765 with fake data, for UI work without keys
```

**Docker / deploy** (Hugging Face Spaces, Render or any container host):
```bash
docker build -t scout . && docker run -p 7860:7860 --env-file .env scout
```

---

## Architecture

```mermaid
graph TD
  START([start]) --> load_prefs
  load_prefs --> intake
  intake -. unclear .-> clarify["clarify ⏸ interrupt()"]
  clarify --> intake
  intake -. clear .-> plan
  plan --> review_plan["review_plan ⏸ interrupt()"]
  review_plan --> fetch_agent
  fetch_agent -. tool calls .-> tools["tools (search_jobs)"]
  tools --> fetch_agent
  fetch_agent -. done .-> collect
  collect -. "too few & retries < 2" .-> broaden
  broaden --> fetch_agent
  collect -. "Send × N" .-> analyse_batch
  collect -. "0 postings" .-> merge
  analyse_batch --> merge
  merge --> write_brief --> save_prefs --> END([end])
```

| Node | What it does | LLM? |
|---|---|---|
| `load_prefs` | Reads the user's saved preferences from the Store | no |
| `intake` | Parses the request into a `HiringRequest` and decides whether to ask questions. Fixed rules back up the LLM for the classic cases (one-word role, US state, no location) | yes, structured |
| `clarify` | `interrupt()` with 1–3 questions; on resume, answers go into `qa_log` and the run loops back to intake | no |
| `plan` | Writes a `SearchPlan`: title variants, location, a fallback location, date window, target count | yes, structured |
| `review_plan` | `interrupt()` with the plan; you approve or edit it. Edits are checked against the Pydantic schema | no |
| `fetch_agent` | A model with `search_jobs` bound picks titles and pages, with at most 8 calls per round | yes, tool calling |
| `tools` | LangGraph `ToolNode` that calls Adzuna (cache, timeout, backoff) | no |
| `collect` | Removes duplicates (by id, then by title + company + city) and off-target titles | no |
| `broaden` | Retry 1: drops seniority words and widens the date window. Retry 2: uses the plan's broader location | no |
| `analyse_batch` | Runs in parallel via `Send`. Per posting: relevant to the role? skills, pay period, work mode | yes, structured |
| `merge` | Computes the stats and builds the "facts" each insight must cite | no |
| `write_brief` | Writes a `BriefDraft` with structured output, checks its numbers, and assembles the `MarketBrief` | yes, structured |
| `save_prefs` | Writes currency and recent searches to the Store | no |

### Routing decisions (conditional edges)
1. **`route_after_intake`**: `clarify` if the request is ambiguous. It asks at most twice; after that, the agent uses its
   stated assumptions and records them in the run notes.
2. **`route_after_collect`**: `broaden` if fewer than 30 relevant postings were found and fewer than 2 retries have been used.
   Otherwise the postings are split into batches of 15 and fanned out to `analyse_batch` with `Send`. With zero postings
   the run skips straight to `merge`, which still produces a valid brief explaining why.
3. `route_tools`: the standard agent loop (keep calling tools, or stop and collect).

### State (`scout/state.py`)
| Field | Written by | Purpose |
|---|---|---|
| `raw_request`, `user_id`, `auto_approve` | input | What the user typed, a key into the Store, and whether to skip the plan review |
| `prefs` | load_prefs / save_prefs | Long-term memory loaded into this run |
| `request: HiringRequest` | intake | Typed role, location, country, seniority, work mode, currency |
| `is_clear`, `pending_questions`, `pending_assumptions` | intake | Drive decision 1 and the clarify pause |
| `clarify_rounds`, `qa_log` | clarify | Caps re-asking; the Q&A appears in the run notes |
| `plan: SearchPlan` | plan / review_plan / broaden | The current search |
| `messages` (add_messages) | fetch_agent / tools | Tool-calling conversation |
| `round_start`, `tool_calls_this_round` | review_plan / broaden / fetch_agent | Limits each fetch round's context and tool budget |
| `postings`, `fetched_total` | collect | Deduped, relevant postings, and the raw count |
| `fetch_retries` | broaden | Drives decision 2 (0..2) |
| `analyses` (operator.add) | analyse_batch | Parallel workers append here safely |
| `stats`, `facts` | merge | The numbers, plus citable facts with evidence posting ids |
| `brief`, `brief_markdown` | write_brief | Final output |
| `assumptions`, `errors`, `trace` (operator.add) | many | Run notes and the live timeline |

### Why the numbers can be trusted
- The LLM never does arithmetic. `scout/stats.py` computes everything and writes each finding as a *fact*: its text, the
  number of postings behind it (`n`), a confidence tag and evidence ids.
- The brief prompt must cite a `fact_id` for every insight. `write_brief` checks every number in each LLM sentence against
  the cited fact; a sentence with a number not in the fact is replaced by the fact's own text. The summary is checked the
  same way, with one retry before falling back to a template.
- Recommended skills must exist in the skill counts. The salary band is the computed interquartile range, never an LLM value.

### Confidence thresholds
| Tag | Volume facts | Salary | Skills |
|---|---|---|---|
| High | ≥ 30 postings | ≥ 20 disclosed salaries and IQR/median ≤ 0.6 | ≥ 30 analysed and skill in ≥ 25% of them |
| Medium | 10–29 | ≥ 8 disclosed | skill in ≥ 5 postings |
| Low | < 10 | fewer | fewer |

Why 30: at around 30 postings, a share like "40% ask for Power BI" has a margin of error of about ±18 percentage points,
which is fine for a client conversation. Below 10, one posting moves the number by more than 10 points. The salary spread
test downgrades bands that mix very different jobs, for example contract and permanent, or two seniority levels.

### Hiring outlook
A transparent rule computes a score from demand signals: market volume, i.e. Adzuna's total-match count for the main title (≥ 500 live postings: +2, ≥ 100: +1), employer competition
(≥ 30 distinct employers: +1), urgency (≥ 40% posted in the last week: +1) and seniority (senior or lead: +1). A score of
4 or more means Hard to fill, 2 or more means Competitive, otherwise Favourable. The LLM writes the one-line reason and
may override the label only when the facts contradict it. The rule's suggestion is always shown next to the final label.

### Edge cases
| Case | Handling |
|---|---|
| More than 200 postings | Batches of 15 analysed in parallel with `Send`; at most 300 postings analysed (newest first) |
| Niche role or small town | Broadens twice (titles and date window, then the broader location), then continues; the brief says the evidence is thin and every tag drops to Low |
| Vague request or vague answer | Asks once, re-asks once, then uses the stated assumption and records it |
| Hourly vs annual pay, missing pay | The period comes from the posting text, then the LLM, then the size of the number, and is converted to annual. Adzuna's *predicted* salaries are excluded. Outliers beyond 3× the IQR are dropped. Disclosure % is reported |
| Jobs API 429, 5xx or timeout | 10 s timeout, exponential backoff that respects `Retry-After`, 24 h disk cache. Errors go back to the model as text, the run continues, and the error appears in the run notes |
| LLM returns malformed output, hits a 429, or the model is retired | Pydantic validation, one retry, then the next model in the chain. If every model fails: a deterministic fallback (simple parser, plan-driven fetch, keyword skill matching, or a template brief) |
| Zero postings | A valid brief with Low confidence and an explanation |
| Server restarts mid-pause | The SQLite checkpointer resumes the same thread (there is a test for this) |

## Project layout
```
scout/   models.py  state.py  graph.py  nodes.py  prompts.py  tools.py  llm.py  stats.py  salary.py  skills.py  render.py  cli.py  config.py
api/     server.py          (FastAPI, SSE, resume endpoint, prefs endpoints)
web/     index.html app.css app.js
tests/   offline fake LLM + fake Adzuna; graph, edge-case and utility tests; fake_server.py
samples/ two real runs (clear and ambiguous)
docs/    WRITEUP.md  DEMO_SCRIPT.md  graph.mmd
```

## Known limitations
- **Truncated descriptions.** Adzuna returns only a short snippet of each description, so skill counts are lower bounds
  and mostly reflect skills mentioned early in the ad.
- **Salary sample.** Excluding Adzuna's predicted salaries keeps the band honest but can leave few data points in
  markets where pay is rarely disclosed (common in India). The band is labelled with its sample size.
- **Currency conversion** uses a fixed approximate rate table, clearly labelled. The default is the market's local currency.
- **Volume uses Adzuna's total-match count**, which reflects keyword matching, so it can include near-miss titles. The
  analysed sample (≤ 300 postings, relevance-ordered) is what every other figure is computed from.
- **Demand only.** Adzuna has postings, not candidates, so the outlook infers talent scarcity from employer demand.
  A real supply signal (applicants per posting, LinkedIn talent pool) would sharpen it.
- **Groq free tier** has tokens-per-minute limits. Large runs slow down on 429s, which the client retries automatically.
- **Relevance** is a two-stage filter (title-word overlap, then the LLM's per-posting check). It can still let in
  near-miss titles or drop unusual titles for the same job.
- **Adzuna coverage** is limited to its supported countries (19).
