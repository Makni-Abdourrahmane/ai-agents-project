"""Stage: the human approval gate. Week 8, written for the application.

Exactly one step is gated: submitting a case, because it is the one step
that is irreversible and visible outside the system (it logs a ticket that
staff act on). Answering a question, routing, and retrieval are not gated:
they write nothing, and gating them would train the approver to click
through.

The gate is week 8's `submit` node: a one-node LangGraph whose `interrupt`
pauses the run, with a SqliteSaver checkpoint, so the pause is a real,
resumable state rather than a variable. Above the interrupt, read only:
everything above it runs again on resume.

    request_approval(payload, unattended) -> {"verdict", "by", "arguments"}

Unattended (batch mode, week 10), or with no terminal to ask: nobody is
there, so the gate returns the timeout default immediately. That default
is "timeout", which the pipeline treats as NOT submitted: the case is held
for a person instead of being logged unchecked.
"""

from __future__ import annotations

import json
import sys
import time
from typing import TypedDict

from project.trace import repo_root

DB = repo_root() / "artifacts" / "app_approvals.sqlite"
TIMEOUT_DEFAULT = "timeout"


class GateState(TypedDict):
    payload: dict
    decision: dict


def _submit(state: GateState) -> dict:
    from langgraph.types import interrupt
    # Read only above this line.
    decision = interrupt(state["payload"])
    return {"decision": decision}


def _graph(saver):
    from langgraph.graph import END, START, StateGraph
    g = StateGraph(GateState)
    g.add_node("submit", _submit)
    g.add_edge(START, "submit")
    g.add_edge("submit", END)
    return g.compile(checkpointer=saver)


def _ask_in_terminal(payload: dict) -> dict:
    print("\n  APPROVAL NEEDED before an irreversible step")
    print(f"    action:    {payload['action']}   case: {payload['case_id']}")
    print(f"    arguments: {json.dumps(payload['arguments'], ensure_ascii=False)}")
    for item in payload.get("evidence", [])[:3]:
        line = " ".join(str(item).split())
        print(f"    evidence:  {line[:110]}{'...' if len(line) > 110 else ''}")
    if payload.get("degraded"):
        print(f"    DEGRADED, missing: {payload.get('missing')}")
    answer = input("  approve / reject / edit field=value : ").strip()
    if answer.startswith("edit"):
        args = dict(payload["arguments"])
        for pair in answer[4:].split(","):
            if "=" in pair:
                k, _, v = pair.partition("=")
                args[k.strip()] = v.strip()
        return {"verdict": "edit", "by": "terminal", "arguments": args}
    verdict = answer if answer in ("approve", "reject") else "reject"
    return {"verdict": verdict, "by": "terminal",
            "arguments": payload["arguments"]}


def request_approval(payload: dict, unattended: bool = False) -> dict:
    if unattended or not sys.stdin.isatty():
        # The decided timeout default, returned at once: nobody is coming.
        return {"verdict": TIMEOUT_DEFAULT, "by": "timeout-default",
                "arguments": payload.get("arguments", {})}

    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command

    DB.parent.mkdir(parents=True, exist_ok=True)
    cfg = {"configurable": {
        "thread_id": f"{payload['case_id']}-{int(time.time() * 1000)}"}}
    with SqliteSaver.from_conn_string(str(DB)) as saver:
        graph = _graph(saver)
        out = graph.invoke({"payload": payload, "decision": {}}, cfg)
        paused = out["__interrupt__"][0].value      # the exact payload
        decision = _ask_in_terminal(paused)
        final = graph.invoke(Command(resume=decision), cfg)
    return final["decision"]
