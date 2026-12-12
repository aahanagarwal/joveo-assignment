"""Typed graph state. Each field is written by a known node (see README, 'State')."""
from __future__ import annotations

import operator
from typing import Annotated, Optional, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph import add_messages

from scout.models import QA, HiringRequest, MarketBrief, Posting, PostingAnalysis, SearchPlan


class ScoutState(TypedDict, total=False):
    # input
    raw_request: str                                   # what the user typed
    user_id: str                                       # key into the long-term Store
    auto_approve: bool                                 # skip the plan-review pause (CLI/batch runs)
    prefs: dict                                        # long-term preferences loaded from the Store
    # intake + clarification (HITL #1)
    request: HiringRequest                             # parsed, typed request
    is_clear: bool                                     # routing flag for route_after_intake
    pending_questions: list[str]                       # questions the clarify node will ask
    pending_assumptions: list[str]                     # fallback interpretation if answers stay vague
    clarify_rounds: int                                # how many times we already asked
    qa_log: list[QA]                                   # questions + answers, for run notes
    # plan (HITL #2)
    plan: SearchPlan
    # fetch loop
    messages: Annotated[list[AnyMessage], add_messages]   # tool-calling conversation
    round_start: int                                   # index in messages where the current fetch round began
    tool_calls_this_round: int
    postings: list[Posting]                            # deduped, relevance-filtered postings so far
    market: dict                                       # largest Adzuna total-match count: {title, total, days}
    fetched_total: int                                 # raw results returned by the API, before dedupe/filter
    fetch_retries: int                                 # broaden count, 0..2
    # analysis (Send fan-out writes here in parallel)
    analyses: Annotated[list[PostingAnalysis], operator.add]
    stats: dict
    facts: list[dict]
    # output
    brief: MarketBrief
    brief_markdown: str
    # bookkeeping, appended by many nodes
    assumptions: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
    trace: Annotated[list[str], operator.add]          # human-readable step log (UI timeline + transcript)


class BatchInput(TypedDict):
    """Payload a Send() hands to one analyse_batch worker."""
    batch: list[Posting]
    batch_index: int
    role: str
    country: str
