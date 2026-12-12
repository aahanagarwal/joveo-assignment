# Demo walkthrough script (target: 2:45)

**Before recording**
- Fill in `.env`, run `uvicorn api.server:app --port 8000` and open http://localhost:8000.
- Run "Engineer, Texas" once beforehand so the Adzuna cache is warm and the live take is fast. In the UI, click "forget"
  for the user so long-term memory starts empty.
- Open in your editor: `scout/graph.py`, `scout/state.py`, `scout/nodes.py` (scroll to `clarify`), `scout/stats.py`.
- Screen layout: browser on the left, editor on the right. Use a large font, at least 16 px.

---

### 0:00–0:15 · The problem
**Show:** the UI's empty state.
**Say:** "A customer success manager gets 'how hard is this role to hire, and what should we pay?' for every campaign.
This agent answers it from live job postings, in a brief where every number traces back to real ads. It's a LangGraph
graph with two human-in-the-loop pauses."

### 0:15–0:45 · The graph
**Show:** `scout/graph.py`, the `build_graph` function (or the "How it works" dialog).
**Say:** "Thirteen nodes, three conditional edges. The first decision, after intake: clarify or plan. The second, after
collect: broaden the search, at most twice, or fan out with the Send API to parallel batch workers. The fetch step is a
real tool-calling loop: the model decides which titles and pages to request from Adzuna."
**Then** switch to `state.py` for 5 seconds: "The state is typed. The fields the parallel workers write use additive
reducers, so the fan-out needs no locking."

### 0:45–1:25 · Live run with the clarifying pause
**Do:** type `Engineer, Texas`, keep "review the search plan" ticked, click Build brief.
**Say while it pauses:** "'Engineer' could be software, civil or mechanical, and Texas could be the whole state or one
city. The graph calls `interrupt()` here." Switch to `nodes.py`, the `clarify` function: "It pauses on this thread, and
the SQLite checkpointer means it would survive a server restart."
**Do:** answer `software` and `Austin`, click Continue.
**Say:** "Resuming sends `Command(resume=...)` to the same thread, and the answers go into state."
**Plan review:** "Second pause: I can approve or edit the search plan before any API call." Add a title such as
`Backend Engineer`, then click Run search.

### 1:25–2:05 · The brief
**Show:** the run log filling in on the left, then the brief.
**Say:** "Here the agent calls the jobs tool, removes duplicates, and analyses batches in parallel." Then on the brief:
"The outlook label, the median and middle 50% of pay, disclosure share, the skills each counted once per posting with
variants like Postgres and PostgreSQL merged, and the top employers."
**Point at the insights table:** "Each insight has a confidence tag and the number of postings behind it. The thresholds
are fixed in code: 30 or more postings is High, under 10 is Low."

### 2:05–2:35 · Why the numbers are trustworthy
**Show:** `scout/stats.py`, the `compute` function, then the number check in `write_brief` in `nodes.py`.
**Say:** "The LLM never does arithmetic. Python computes the stats and writes them as facts with evidence ids. The writer
must cite a fact for every insight, and any sentence whose numbers aren't in that fact gets replaced. Adzuna's predicted
salaries are excluded, and hourly or monthly pay is converted to annual."

### 2:35–2:45 · Robustness and close
**Show:** the Run notes section of the brief, then the terminal running `pytest -q` (green).
**Say:** "Run notes list the questions, assumptions and any handled errors. Rate limits, timeouts, malformed LLM output
and zero results are all covered by offline tests. A Store remembers my currency across runs. Thanks."

---

## Live-interview cheat sheet

| They ask | Short answer |
|---|---|
| Why a fixed rule for the outlook instead of the LLM? | It's reproducible and explainable; the LLM gives the reason and may override, but the rule's label is always shown |
| Why batches of 25 when the spec says split above 200? | The real limit is Groq's free-tier tokens per minute, not the context window. Small batches also keep each call's output reliable, and with `Send` they run in parallel |
| How does resuming work? | `interrupt(payload)` saves a checkpoint and returns the payload to the caller. `Command(resume=value)` on the same `thread_id` re-runs that node, and `interrupt` returns the value |
| What if the user's answer is vague? | Intake re-asks once (at most 2 rounds). Then it uses `assumptions_if_unanswered` and writes them into the run notes |
| What if the LLM goes down? | Fallback model chain. Then deterministic fallbacks: a simple parser, plan-driven fetch, keyword skill matching, a template brief. The run always ends with a valid brief |
| How do you stop the LLM inventing numbers? | Facts are computed in Python. Every number in an insight is checked against the cited fact, and the summary is checked against all facts |
| Hourly vs annual? | The period comes from the posting text, then the LLM's field, then the size of the number. It's converted to annual, and outliers beyond 3× the IQR are dropped |
| Why does deduplication use title + company + city? | The same job is often reposted with a new id, or syndicated by agencies |
| Why tool calling, when a loop would do? | The spec asks for it. It also lets the model decide which titles deserve more pages. There's a cap of 8 calls per round, and a deterministic fallback |
| What's in long-term memory? | `SqliteStore`, namespace `("prefs", user_id)`: currency (only if the user set it) and the last 5 searches. It loads in `load_prefs` and saves in `save_prefs` |
| What would you do next? | Full descriptions, calibrated thresholds, a supply-side signal, an evaluation set (see the write-up) |

**For the live run on their role:** if they choose a niche role or a small town, point out the retry entries in the run
log and the "directional" note in the run notes. That is the "enough postings?" decision working.
