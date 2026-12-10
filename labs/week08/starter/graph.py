"""The pipeline as a graph, with one gated step. TODO 3 to 5.

Four nodes. Three of them execute automatically and one stops and asks a
human, and which one is a decision about consequence rather than about
confidence.
"""

from __future__ import annotations

from typing import Annotated, TypedDict

from faults import ContractDrift, FaultPlan
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from retry import StepPolicy, call_with_policy

import tools


def append(a: list, b: list) -> list:
    return a + b


class CaseState(TypedDict):
    case_id: str
    topic: str
    passages: list[str]
    fee: dict
    draft: str
    submitted: bool
    decision: str
    degraded: bool
    missing: Annotated[list[str], append]
    events: Annotated[list[str], append]
    side_effects: Annotated[list[str], append]


SEARCH_POLICY = StepPolicy(attempts=3, base_delay=0.05, jitter=True,
                           max_elapsed=3.0, on_exhausted="degrade")
FEES_POLICY = StepPolicy(attempts=3, base_delay=0.05, jitter=True,
                         max_elapsed=3.0, on_exhausted="degrade")


def validate_fee(value) -> None:
    """TODO 4. Where contract drift is caught.

    Drift is the fault no retry fixes, because the call succeeded. The only
    thing that catches it is a check on the SHAPE of what came back, run on
    the success path. If you have no validation, a renamed field flows all
    the way to the answer and the run reports success.
    """
    if not isinstance(value, dict):
        raise ContractDrift(f"fee is {type(value).__name__}, not an object")
    if "fee_eur" not in value:
        raise ContractDrift(f"no 'fee_eur' field, got {sorted(value)}")
    if not isinstance(value["fee_eur"], (int, float)) or value["fee_eur"] < 0:
        raise ContractDrift(f"fee_eur is not a non-negative number: "
                            f"{value['fee_eur']!r}")
    if not isinstance(value.get("period"), str):
        raise ContractDrift("no 'period' field")


class EmptyResult(Exception):
    """The search succeeded and found nothing. Not retryable: asking again
    returns nothing again. Sent to the fallback instead."""


def validate_passages(value) -> None:
    """Search must return a list of strings. A 200 with an HTML error page
    in it (the malformed fault) is not passages."""
    if not isinstance(value, list) or not all(isinstance(p, str)
                                              for p in value):
        raise ContractDrift(f"search returned {type(value).__name__}, "
                            f"not a list of passages")
    if not value:
        raise EmptyResult("search found no passage")


# --------------------------------------------------------------------------
# TODO 3. The nodes, each with its own policy.
# --------------------------------------------------------------------------

def gather(state: CaseState, plan: FaultPlan) -> dict:
    """TODO 3a. Search, with retries and a fallback.

    Three cases, and the middle one is the interesting one:

      the call failed after everything    -> degraded, say search is down
      the call SUCCEEDED and returned []  -> decide, and be able to defend it
      the call succeeded with passages    -> note if the fallback was used

    An empty result is not an error and it is not a success either. It is
    the tool saying it does not cover this. Treating it as a success is how
    a pipeline answers a question from nothing.

    Record what is absent in `missing` so `draft` can say it out loud, and
    append to `events` so the checkpoint has something to count.
    """
    res = call_with_policy(tools.search, plan, state["topic"],
                           policy=SEARCH_POLICY,
                           fallback=tools.keyword_fallback,
                           validate=validate_passages)
    events = [f"gather:{res.outcome}:x{res.tries}"]
    if not res.ok:
        # Covers both "search is down" and "search and its fallback found
        # nothing". Either way the answer must not be written from nothing.
        empty = any("EmptyResult" in (a.error or "") for a in res.attempts)
        what = ("handbook passage (none found)" if empty
                else "handbook passage (search unavailable)")
        return {"passages": [], "degraded": True, "missing": [what],
                "events": events}
    if res.used_fallback:
        events.append("gather:used cached fallback")
    return {"passages": res.value, "events": events}


def price(state: CaseState, plan: FaultPlan) -> dict:
    """TODO 3b. The fee lookup, passing `validate_fee` to the policy.

    This is the step contract drift hits. Without a validator the renamed
    field flows into the answer and the run reports success.
    """
    res = call_with_policy(tools.fees, plan, state["topic"],
                           policy=FEES_POLICY, validate=validate_fee)
    events = [f"price:{res.outcome}:x{res.tries}"]
    if not res.ok:
        return {"fee": {}, "degraded": True, "missing": ["fee"],
                "events": events}
    return {"fee": res.value, "events": events}


def draft(state: CaseState) -> dict:
    """TODO 5. The goal predicate, and what a partial answer says.

    A degraded answer must name what is missing IN THE TEXT THE USER READS.
    An answer that quietly omits the fee is indistinguishable from one where
    there was no fee, and the reader has no way to know which they got.

    A degrade path that returns an empty string is technically graceful and
    completely useless.
    """
    topic = state["topic"]
    missing = sorted(set(state.get("missing", [])))
    parts = []
    if state.get("passages"):
        parts.append(" ".join(state["passages"]))
    fee = state.get("fee") or {}
    if "fee_eur" in fee:
        parts.append(f"Fee: {fee['fee_eur']:.2f} EUR per {fee['period']}.")
    if missing:
        # Said in the text the resident reads, not only in a log.
        parts.append(f"This answer about the {topic} is incomplete: the "
                     f"{' and the '.join(missing)} could not be retrieved "
                     f"right now. Please telephone the help desk on "
                     f"4796-2222 to confirm.")
    text = " ".join(parts) or (f"I could not find anything about the "
                               f"{topic}. Please telephone the help desk "
                               f"on 4796-2222.")
    return {"draft": text, "degraded": bool(missing),
            "events": [f"draft:{'degraded' if missing else 'complete'}"]}


def submit(state: CaseState) -> dict:
    """The gated step. Exactly one, chosen by consequence.

    Everything above the interrupt runs AGAIN on resume, because the node
    re-executes from its first line. Put nothing here that writes.

    And the part the state will not show you: the first execution never
    returns, so its return value is discarded while whatever it did to the
    outside world is not. A write above this line happens twice and appears
    once. `02_gate.py` demonstrates it.
    """
    decision = interrupt({
        "action": "submit_case",
        "case_id": state["case_id"],
        # The exact arguments, not a summary the model wrote. The model
        # whose judgment you are checking would also be writing the account
        # of it.
        "arguments": {"topic": state["topic"], "fee": state.get("fee", {})},
        "evidence": state.get("passages", []),
        "degraded": state.get("degraded", False),
        "missing": sorted(set(state.get("missing", []))),
    })

    verdict = decision.get("verdict")
    if verdict == "approve":
        return {"submitted": True, "decision": "approve",
                "side_effects": [f"SUBMITTED {state['case_id']}"],
                "events": [f"gate:approve:{decision.get('by', '?')}"]}
    if verdict == "edit":
        edited = decision.get("arguments", {})
        return {"submitted": True, "decision": "edit",
                "fee": edited.get("fee", state.get("fee", {})),
                "side_effects": [f"SUBMITTED {state['case_id']} (edited)"],
                "events": [f"gate:edit:{decision.get('by', '?')}"]}
    return {"submitted": False, "decision": verdict or "reject",
            "events": [f"gate:{verdict or 'reject'}:"
                       f"{decision.get('by', '?')}"]}


def build(plan: FaultPlan, saver):
    graph = StateGraph(CaseState)
    graph.add_node("gather", lambda s: gather(s, plan))
    graph.add_node("price", lambda s: price(s, plan))
    graph.add_node("draft", draft)
    graph.add_node("submit", submit)
    graph.add_edge(START, "gather")
    graph.add_edge("gather", "price")
    graph.add_edge("price", "draft")
    graph.add_edge("draft", "submit")
    graph.add_edge("submit", END)
    return graph.compile(checkpointer=saver)


def initial(case_id: str, topic: str) -> CaseState:
    return {"case_id": case_id, "topic": topic, "passages": [], "fee": {},
            "draft": "", "submitted": False, "decision": "",
            "degraded": False, "missing": [], "events": [],
            "side_effects": []}
