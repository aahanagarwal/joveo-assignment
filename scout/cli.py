"""Terminal runner.

    python -m scout.cli "Data Analyst, Bangalore"
    python -m scout.cli "Engineer, Texas" --out samples/ambiguous_engineer_texas
    python -m scout.cli "Engineer, Texas" --answers "software|Austin" --auto-approve   # scripted
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from langgraph.types import Command

from scout.graph import RUN_CONFIG, build_persistent_graph


def _ask_clarify(payload, scripted):
    print("\n? The agent needs a bit more detail:")
    answers = []
    for i, q in enumerate(payload["questions"]):
        if scripted:
            a = scripted.pop(0) if scripted else ""
            print(f"  {q}\n  > {a}")
        else:
            a = input(f"  {q}\n  > ")
        answers.append(a)
    return {"answers": answers}


def _ask_plan(payload):
    p = payload["plan"]
    print(f"\n? Search plan: titles={p['titles']}, location='{p['location'] or p['country']}', "
          f"last {p['max_days_old']} days, target {p['target_postings']}")
    if not sys.stdin.isatty():           # scripted run: approve as-is
        print("  > (approved)")
        return {"action": "approve"}
    reply = input("  Enter to approve, or type new comma-separated titles: ").strip()
    if not reply:
        return {"action": "approve"}
    return {"action": "edit", "plan": {"titles": [t.strip() for t in reply.split(",") if t.strip()][:5]}}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--user", default="cli")
    ap.add_argument("--auto-approve", action="store_true", help="skip the plan review pause")
    ap.add_argument("--answers", default="", help="pipe-separated answers for clarifying questions (non-interactive)")
    ap.add_argument("--out", default="", help="folder to write brief.json, brief.md and transcript.md")
    args = ap.parse_args(argv)

    app, _ = build_persistent_graph()
    tid = f"cli-{uuid.uuid4().hex[:8]}"
    cfg = {"configurable": {"thread_id": tid}, **RUN_CONFIG}
    scripted = [a.strip() for a in args.answers.split("|")] if args.answers else None
    pauses = []
    inp = {"raw_request": args.request, "user_id": args.user, "auto_approve": args.auto_approve}
    print(f"Run {tid}: {args.request}")
    while True:
        interrupted = None
        for update in app.stream(inp, cfg, stream_mode="updates"):
            for node, delta in update.items():
                if node == "__interrupt__":
                    interrupted = delta[0].value
                elif isinstance(delta, dict):
                    for line in delta.get("trace", []):
                        print(f"  [{node}] {line}")
        if not interrupted:
            break
        pauses.append(interrupted)
        resume = _ask_clarify(interrupted, scripted) if interrupted["type"] == "clarify" else _ask_plan(interrupted)
        pauses[-1] = {**interrupted, "resume": resume}
        inp = Command(resume=resume)

    state = app.get_state(cfg).values
    brief, md = state["brief"], state["brief_markdown"]
    print("\n" + md)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "brief.json").write_text(brief.model_dump_json(indent=2))
        (out / "brief.md").write_text(md)
        t = [f"# Run transcript", "", f"- Request: `{args.request}`", f"- Thread: `{tid}`", "", "## Pauses", ""]
        for p in pauses:
            if p["type"] == "clarify":
                t += [f"**Clarify (round {p['round']})**", ""] + [
                    f"- Q: {q}\n  - A: {a}" for q, a in zip(p["questions"], p["resume"]["answers"])] + [""]
            else:
                t += ["**Plan review**", "", f"```json\n{json.dumps(p['plan'], indent=2)}\n```",
                      f"User: {json.dumps(p['resume'])}", ""]
        if not pauses:
            t += ["None — the request was clear" + (" and the plan was auto-approved." if args.auto_approve else "."), ""]
        t += ["## Node trace", ""] + [f"{i + 1}. {line}" for i, line in enumerate(state.get("trace", []))]
        (out / "transcript.md").write_text("\n".join(t) + "\n")
        print(f"Saved to {out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
