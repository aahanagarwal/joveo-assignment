# Talent Market Scout: write-up

## Architecture
The agent is a single LangGraph `StateGraph` with 13 nodes over a typed `ScoutState`. I split responsibilities by **who is
trusted with what**: the LLM handles language (reading the request, choosing title variants, judging whether a posting is
on-role, extracting skills, phrasing the brief). Python handles everything that must be correct (deduplication, salary
normalisation, quartiles, counts, confidence tags, the outlook rule). The `merge` node turns the numbers into **facts**,
each with an id, its text, the number of postings behind it and evidence posting ids. The brief writer must cite a fact for
every insight, and `write_brief` replaces any sentence whose numbers are not in the cited fact. That is how every number
in the brief traces back to real postings.

Routing lives in the graph, not in prompts: `route_after_intake` (clarify or plan), `route_tools` (the agent loop) and
`route_after_collect` (broaden, at most twice, or fan out with `Send` to parallel `analyse_batch` workers). State fields
that several nodes write in parallel (`analyses`, `assumptions`, `errors`, `trace`) use `operator.add` reducers, so the
fan-out needs no locking. Fetching uses real tool calling: `search_jobs` is a `@tool` bound to the model. The tool returns
a short summary for the model and the parsed postings as the `ToolMessage` artifact, so postings never pass through the
LLM's output, where numbers could be mangled.

## Human-in-the-loop
There are two pauses, both using `interrupt()` and resumed with `Command(resume=...)` on the same `thread_id`:
1. **`clarify`** runs when intake judges the request ambiguous ("Engineer, Texas"). Fixed rules back up the LLM for the
   classic cases. The answers are added to `qa_log`, and the graph returns to `intake` to re-assess. A vague answer earns
   one more question at most; after that the agent picks the most likely meaning and records it in the run notes.
2. **`review_plan`** shows the search plan; the user approves it or edits titles, location and date window. Edits are
   checked against the `SearchPlan` schema; an invalid edit is ignored and recorded.

The checkpointer is SQLite, so a paused run survives a server restart (tested). The web UI streams node updates over SSE,
renders each pause as a form, and posts the answer to `/api/runs/{thread}/resume`. The URL carries the thread id, so a
page reload restores either the pending pause or the finished brief.

## Failure modes (honest)
- **Skill counts are lower bounds.** Adzuna returns only a short snippet of each description, so skills mentioned late in
  an ad are missed.
- **Salary period guessing can be wrong.** When a posting doesn't state the period, I infer it from the size of the
  number (for example INR 60,000 is read as monthly). Outlier trimming limits the damage but won't catch every mistake.
- **Excluding predicted salaries shrinks the sample.** In India especially, few postings disclose pay, so the band is
  often Medium or Low confidence.
- **The outlook sees only demand.** Without candidate-supply data, "Hard to fill" really means "heavy employer demand",
  not proven scarcity. The rule is simple and its thresholds were chosen by judgement, not calibrated.
- **Relevance is imperfect.** Title-word overlap followed by an LLM check can still let in near-miss roles, for example
  "Data Engineer" for "Data Analyst".
- **Broadening can be too wide.** Retry 2 moves to the plan's broader location (a city's state, or the whole country),
  which can blend markets. The brief always says when this happened.
- **Found in live testing and fixed:** the model asked a question about "Data Analyst, Bangalore", which is already
  clear, so a rule now skips optional questions when the role is qualified and the location is a city. Tool-call JSON from
  `gpt-oss-20b` broke on large batches, so batch analysis uses strict JSON-schema decoding. Fetching by date order made
  "% posted this week" meaningless, so results now come in relevance order.
- **Rate limits degrade quality quietly.** When Groq's per-minute budget runs out, a batch can fall back to keyword
  skill matching. The run log and run notes record this, but the brief still looks complete.
- **The LLM can misjudge ambiguity.** The fixed rules catch the obvious cases; subtle ones ("Associate, NYC") rely on the
  model.

## What's next
- Read full job descriptions from employer pages where their terms allow it, to improve skill counts.
- Calibrate the confidence thresholds and outlook weights against historical time-to-fill data from Joveo's campaigns.
- Add a supply signal (applicants per posting, or talent pool size) to make the outlook two-sided.
- Use a live FX source, and a per-market model of salary periods.
- Compare against previous runs from the Store to show trends ("median pay up 8% since last month").
- Add evaluation: a labelled set of requests and postings to score clarify precision, relevance accuracy and skill extraction.
