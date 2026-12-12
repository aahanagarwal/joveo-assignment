"""FastAPI wrapper: streams graph progress as Server-Sent Events and handles both pauses.

POST /api/runs                  {request, user_id, auto_approve} -> SSE stream (starts a new thread)
POST /api/runs/{thread}/resume  {resume: any}                    -> SSE stream (continues the same thread)
GET  /api/runs/{thread}                                          -> current state (reload-safe)
GET  /api/prefs/{user}  DELETE /api/prefs/{user}                 -> long-term memory
GET  /api/graph                                                  -> Mermaid source of the graph
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field

from scout.graph import RUN_CONFIG, build_persistent_graph

app = FastAPI(title="Talent Market Scout")
graph, store = build_persistent_graph()
WEB = Path(__file__).resolve().parent.parent / "web"


class StartRun(BaseModel):
    request: str = Field(min_length=3, max_length=300)
    user_id: str = Field(default="default", max_length=64, pattern=r"^[\w.-]+$")
    auto_approve: bool = False


class Resume(BaseModel):
    resume: dict | list | str


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _stream(inp, thread_id: str):
    cfg = {"configurable": {"thread_id": thread_id}, **RUN_CONFIG}
    yield _sse("thread", {"thread_id": thread_id})
    try:
        for update in graph.stream(inp, cfg, stream_mode="updates"):
            for node, delta in update.items():
                if node == "__interrupt__":
                    yield _sse("interrupt", delta[0].value)
                    return
                lines = delta.get("trace", []) if isinstance(delta, dict) else []
                yield _sse("step", {"node": node, "lines": lines})
        values = graph.get_state(cfg).values
        if "brief" in values:
            yield _sse("done", {"brief": values["brief"].model_dump(mode="json"), "markdown": values["brief_markdown"]})
    except Exception as e:   # never leave the UI hanging; the checkpoint lets the user retry the same thread
        yield _sse("error", {"message": f"{type(e).__name__}: {str(e)[:300]}"})


@app.post("/api/runs")
def start(body: StartRun):
    tid = uuid.uuid4().hex[:12]
    inp = {"raw_request": body.request.strip(), "user_id": body.user_id, "auto_approve": body.auto_approve}
    return StreamingResponse(_stream(inp, tid), media_type="text/event-stream")


@app.post("/api/runs/{thread_id}/resume")
def resume(thread_id: str, body: Resume):
    cfg = {"configurable": {"thread_id": thread_id}}
    if not graph.get_state(cfg).next:
        raise HTTPException(409, "This run is not paused")
    return StreamingResponse(_stream(Command(resume=body.resume), thread_id), media_type="text/event-stream")


@app.get("/api/runs/{thread_id}")
def get_run(thread_id: str):
    snap = graph.get_state({"configurable": {"thread_id": thread_id}})
    if not snap.values:
        raise HTTPException(404, "Unknown run")
    v = snap.values
    pending = [i.value for t in snap.tasks for i in t.interrupts]
    return {"next": list(snap.next), "interrupt": pending[0] if pending else None, "trace": v.get("trace", []),
            "brief": v["brief"].model_dump(mode="json") if "brief" in v else None,
            "markdown": v.get("brief_markdown")}


@app.get("/api/prefs/{user_id}")
def get_prefs(user_id: str):
    item = store.get(("prefs", user_id), "defaults")
    return item.value if item else {}


@app.delete("/api/prefs/{user_id}")
def forget_prefs(user_id: str):
    store.delete(("prefs", user_id), "defaults")
    return {"ok": True}


@app.get("/api/graph")
def graph_mermaid():
    return {"mermaid": graph.get_graph().draw_mermaid()}


@app.get("/api/health")
def health():
    return {"ok": True, "groq": bool(os.getenv("GROQ_API_KEY")), "adzuna": bool(os.getenv("ADZUNA_APP_ID"))}


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")
