"""The Talent Market Scout graph.

START -> load_prefs -> intake -(unclear)-> clarify [interrupt] -> intake
                              -(clear)--> plan -> review_plan [interrupt] -> fetch_agent <-> tools
fetch_agent -> collect -(too few, retries<2)-> broaden -> fetch_agent
                       -(enough or retries used)-> Send x N analyse_batch -> merge -> write_brief -> save_prefs -> END
"""
from __future__ import annotations

import sqlite3

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.memory import InMemoryStore

from scout import config, nodes
from scout.state import ScoutState
from scout.tools import search_jobs


# Our Pydantic models live in checkpoints; allow-list them explicitly instead of trusting any module.
SERDE = JsonPlusSerializer(allowed_msgpack_modules=[("scout.models", n) for n in (
    "HiringRequest", "QA", "SearchPlan", "Posting", "PostingAnalysis", "MarketBrief", "Insight", "Recommendations",
    "SalaryBand", "HiringOutlook", "RunNotes")])


def build_graph(checkpointer=None, store=None):
    g = StateGraph(ScoutState)
    g.add_node("load_prefs", nodes.load_prefs)
    g.add_node("intake", nodes.intake)
    g.add_node("clarify", nodes.clarify)
    g.add_node("plan", nodes.plan)
    g.add_node("review_plan", nodes.review_plan)
    g.add_node("fetch_agent", nodes.fetch_agent)
    g.add_node("tools", ToolNode([search_jobs]))
    g.add_node("collect", nodes.collect)
    g.add_node("broaden", nodes.broaden)
    g.add_node("analyse_batch", nodes.analyse_batch)
    g.add_node("merge", nodes.merge)
    g.add_node("write_brief", nodes.write_brief)
    g.add_node("save_prefs", nodes.save_prefs)

    g.add_edge(START, "load_prefs")
    g.add_edge("load_prefs", "intake")
    g.add_conditional_edges("intake", nodes.route_after_intake, ["clarify", "plan"])   # decision 1
    g.add_edge("clarify", "intake")
    g.add_edge("plan", "review_plan")
    g.add_edge("review_plan", "fetch_agent")
    g.add_conditional_edges("fetch_agent", nodes.route_tools, ["tools", "collect"])
    g.add_edge("tools", "fetch_agent")
    g.add_conditional_edges("collect", nodes.route_after_collect, ["broaden", "analyse_batch", "merge"])  # decision 2
    g.add_edge("broaden", "fetch_agent")
    g.add_edge("analyse_batch", "merge")
    g.add_edge("merge", "write_brief")
    g.add_edge("write_brief", "save_prefs")
    g.add_edge("save_prefs", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver(serde=SERDE), store=store or InMemoryStore())


def build_persistent_graph(db_path: str = config.DB_PATH):
    """SQLite checkpointer (paused runs survive restarts) + SQLite Store (preferences across runs)."""
    from pathlib import Path

    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.store.sqlite import SqliteStore

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    store_conn = sqlite3.connect(db_path.replace(".db", "") + "_store.db", check_same_thread=False, isolation_level=None)
    store = SqliteStore(store_conn)
    store.setup()
    return build_graph(SqliteSaver(conn, serde=SERDE), store), store


RUN_CONFIG = {"recursion_limit": 80, "max_concurrency": 4}
