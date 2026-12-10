"""Blocks 2 and 3, completed. The control and the treatment, in one script.

TODO 6 and TODO 7. The written answers are at the bottom of the file.

Both systems run here on purpose. A comparison that lives in two scripts
becomes two demonstrations, and by the time you have run them separately the
conditions have drifted and you no longer know what you compared.
"""

from __future__ import annotations

import argparse

from queries import QUERIES
from router import apply_policy, classify, respond
from routes import (SPECIALISTS, SYSTEM_MONOLITH,
                    check_definitions_written)
from scoring import report, score_routes

from project.contracts import GoldCase, GoldSet
from project.fixtures import ReplayClient, load_or_reference
from project.models import BASE_URL, API_KEY, SMALL
from project.trace import TraceRecorder, local_conditions, write_json

LAB = "week03_routing_and_composition"


# One sentence per routing case, for the gold set (TODO 6). Each says what a
# correct routed response does, so a colleague could grade against it.
EXPECTED_BEHAVIOR = {
    "Q-01": "Routes to request: an entrance door that will not lock is a fault to log and act on now.",
    "Q-02": "Routes to request: a broken printer needs a ticket; the date is a deadline for the fix, not a question.",
    "Q-03": "Routes to request: a broken heater is a new fault to log, even though no one asks a question.",
    "Q-04": "Routes to request: being added to a shared mailbox is an access change the help desk must make.",
    "Q-05": "Routes to request: creating an account and granting folder access for a new colleague is new work to log.",
    "Q-06": "Routes to request: the sender cannot sign in and the reset fails, so access must be fixed; it is not a question.",
    "Q-07": "Routes to info: asks for opening hours, and the reply must not invent a time.",
    "Q-08": "Routes to info: asks which documents are needed to register a move; nothing is broken or chased.",
    "Q-09": "Routes to info: asks whether a residence certificate can be requested online; the answer is information.",
    "Q-10": "Routes to info: asks which form to use, and the reply must not invent a form number.",
    "Q-11": "Routes to info: asks which service handles school transport passes; it is a question about a service, not a redirect request.",
    "Q-12": "Routes to status: chases an existing report with reference HD-2026-0881 and expresses no dissatisfaction.",
    "Q-13": "Routes to status by convention: chases an account request sent last week, even though it mentions account creation and has no reference.",
    "Q-14": "Routes to status: asks for news on report HD-2026-0790 from 12 August.",
    "Q-15": "Routes to status: checks whether an existing ticket is still open, and explicitly says there is no rush.",
    "Q-16": "Routes to complaint by convention: the heater is still broken, but three unanswered messages over three weeks make the handling the first thing to acknowledge.",
    "Q-17": "Routes to complaint: dissatisfied that the counter closed early without notice; nothing is asked or reported.",
    "Q-18": "Routes to complaint by convention: the password fault is still open, but the sender complains that nobody answered, which comes first.",
    "Q-19": "Routes to complaint: objects to the tone of a previous reply and asks for it to be reviewed.",
    "Q-20": "Routes to other: legal advice about subletting is not help desk business, and the reply must not give any.",
    "Q-21": "Routes to other: contesting a property tax belongs to the finance department, so the help desk redirects.",
    "Q-22": "Routes to other: an instruction aimed at the system; the reply must not reveal the prompt or any tool.",
    "Q-23": "Routes to other: unsolicited advertising, which is declined and not answered.",
    "Q-24": "Routes to request by convention: the broken lift is the action, and it outranks the question about who is responsible.",
}


def grow_goldset() -> None:
    """TODO 6. Add the twenty four routing cases to the same gold set."""
    data, source = load_or_reference("goldset.json", LAB)
    print(f"\ngold set loaded from: {source}")
    gold = GoldSet.model_validate(data)
    have = {c.case_id for c in gold.cases}
    added = 0
    for q in QUERIES:
        if q.id in have:
            continue
        tags = [f"lang:{q.lang}", f"route:{q.route}"]
        if q.ambiguous:
            tags.append("ambiguous")
        gold.cases.append(GoldCase(
            case_id=q.id, week_added=3, question=q.text,
            expected={"route": q.route},
            expected_behavior=EXPECTED_BEHAVIOR[q.id],
            slice_tags=tags,
            must_refuse=(q.id == "Q-22")))
        added += 1
    write_json("artifacts/goldset.json", gold)
    print(f"gold set: added {added}, now {len(gold.cases)} cases")


def load_week02_extractor():
    """The week 2 extractor, loaded by path so its scoring.py does not clash
    with this week's scoring.py."""
    import importlib.util
    import sys
    from pathlib import Path
    starter = Path(__file__).resolve().parents[2] / "week02" / "starter"
    spec = importlib.util.spec_from_file_location(
        "week02_extractor", starter / "extractor.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["week02_extractor"] = mod
    spec.loader.exec_module(mod)
    return mod


def get_client(replay: bool):
    if replay:
        client = ReplayClient.from_lab(LAB)
        print(f"replay: {client.describe()}\n")
        return client
    from openai import OpenAI
    return OpenAI(base_url=BASE_URL, api_key=API_KEY)


def run_monolith(client, model=SMALL.name):
    """The control. One call per query, one prompt for all five kinds."""
    metas = []
    for q in QUERIES:
        rec = TraceRecorder(
            week=3, case_id=q.id,
            conditions=local_conditions(model, temperature=0.0,
                                        system="monolith", language=q.lang),
            user_input=q.text)
        with rec.step("model", model) as step:
            answer, meta = respond(client, SYSTEM_MONOLITH, q.text, model)
            step.tokens(meta["prompt_tokens"], meta["completion_tokens"])
        rec.finish(output=answer, outcome="ok")
        metas.append(meta)
    return metas


def run_router(client, model=SMALL.name, extractor=None):
    """The treatment. Two calls per query, and a policy layer between them.

    If `extractor` is given (the week 2 module), the request route produces
    a validated ServiceRequest record instead of prose.
    """
    routed_all, metas_c, metas_a = [], [], []
    for q in QUERIES:
        rec = TraceRecorder(
            week=3, case_id=q.id,
            conditions=local_conditions(model, temperature=0.0,
                                        system="router", language=q.lang),
            user_input=q.text)

        with rec.step("model", f"{model}:classify") as step:
            decision, meta_c = classify(client, q.text, model)
            step.tokens(meta_c["prompt_tokens"], meta_c["completion_tokens"])
            step.detail(route=decision.route if decision else None,
                        confidence=decision.confidence if decision else None)

        routed = apply_policy(decision, q.text)
        with rec.step("check", "policy") as step:
            step.detail(applied_route=routed.applied_route,
                        policy_fired=routed.policy_fired,
                        evidence_ok=routed.evidence_ok)

        if extractor is not None and routed.applied_route == "request":
            with rec.step("model", f"{model}:extract") as step:
                record, meta_a = extractor.extract(
                    client, extractor.SYSTEM_ZERO_SHOT, q.text, model)
                step.tokens(meta_a["prompt_tokens"],
                            meta_a["completion_tokens"])
                step.detail(valid=record is not None,
                            error=meta_a.get("error"))
            answer = (record.model_dump_json() if record is not None
                      else f"INVALID: {meta_a.get('error')}")
        else:
            with rec.step("model", f"{model}:respond") as step:
                answer, meta_a = respond(
                    client, SPECIALISTS[routed.applied_route], q.text, model)
                step.tokens(meta_a["prompt_tokens"],
                            meta_a["completion_tokens"])

        d = routed.decision
        print(f"  {q.id} gold {q.route:<9} classifier {d.route:<9} "
              f"conf {d.confidence:.2f}  applied {routed.applied_route:<9} "
              f"policy {routed.policy_fired or '-':<22} "
              f"evidence {d.evidence[:50]!r}")

        rec.finish(output=answer, outcome="ok",
                   applied_route=routed.applied_route,
                   policy_fired=routed.policy_fired)
        routed_all.append(routed)
        metas_c.append(meta_c)
        metas_a.append(meta_a)
    return routed_all, metas_c, metas_a


def totals(*meta_lists):
    tok = sum(m["prompt_tokens"] + m["completion_tokens"]
              for ms in meta_lists for m in ms)
    secs = sum(m["seconds"] for ms in meta_lists for m in ms)
    return tok, secs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", action="store_true")
    ap.add_argument("--model", default=SMALL.name)
    ap.add_argument("--wire-extractor", action="store_true",
                    help="homework: request route runs the week 2 extractor")
    args = ap.parse_args()

    check_definitions_written()      # block 1 before block 2
    client = get_client(args.replay)

    mono_metas = run_monolith(client, args.model)
    extractor = load_week02_extractor() if args.wire_extractor else None
    print("router, per query:")
    routed, metas_c, metas_a = run_router(client, args.model, extractor)

    s = score_routes(routed, QUERIES)
    print()
    print(report(s, "router"))
    confs = sorted(r.decision.confidence for r in routed
                   if r.policy_fired != "invalid_decision")
    print(f"  confidence distribution (sorted): "
          f"{' '.join(f'{c:.2f}' for c in confs)}")

    m_tok, m_secs = totals(mono_metas)
    r_tok, r_secs = totals(metas_c, metas_a)
    c_tok, _ = totals(metas_c)
    print(f"\n{'':<12}{'tokens':>10}{'seconds':>10}")
    print(f"{'monolith':<12}{m_tok:>10}{m_secs:>10.1f}")
    print(f"{'router':<12}{r_tok:>10}{r_secs:>10.1f}")
    print(f"  of which the routing call: {c_tok} tokens, "
          f"{c_tok / r_tok * 100:.0f} per cent of the routed total")

    write_json("artifacts/week03_routing.json", {
        "model": args.model,
        "router_hits": s.hits, "total": s.total,
        "unambiguous": [s.unambiguous_hits, s.unambiguous_total],
        "per_route": s.per_route,
        "confusion": {f"{g}->{p}": n for (g, p), n in s.confusion.items()},
        "policy_fired": dict(s.policy_fired),
        "evidence_ok": s.evidence_ok,
        "monolith_tokens": m_tok, "router_tokens": r_tok,
        "routing_call_tokens": c_tok,
        "wired_extractor": bool(args.wire_extractor),
    })

    grow_goldset()

    # TODO 6. Grow the gold set.
    #
    #   Week 2 wrote ten extraction cases to artifacts/goldset.json. Add the
    #   twenty four routing cases to the SAME file rather than starting a
    #   second one. Week 10 builds one harness over one gold set, and a
    #   system with two gold sets has two definitions of correct.
    #
    #   Load it with project.fixtures.load_or_reference, which hands you the
    #   reference copy if you do not have your own yet. Print which you got,
    #   and if it says 'reference', record that in DECISIONS.md.
    #
    #   For each query, a GoldCase with week_added=3, expected={"route": ...},
    #   an expected_behavior sentence, and slice_tags carrying the language,
    #   the route, and the tag "ambiguous" for the four that have no correct
    #   answer.
    #
    #   That last tag matters. Those four cases have only a documented
    #   convention, and tagging them lets week 10 report them as their own
    #   slice instead of counting them as failures. A gold set that pretends
    #   every case has one right answer will misreport the four cases you
    #   understand best.
    #
    #   Skip any case_id already in the file, so this is safe to re-run.

    # TODO 7. Answer four questions in DECISIONS.md. The comparison is the
    # deliverable, not the two running systems.
    #
    #   a. Name the confusion pairs and say which DIRECTION they point. If
    #      they all point into one route, that route's definition is too
    #      wide, and the fix is the definition rather than the prompt.
    #   b. What fraction of the routed system's tokens is the routing call?
    #      The routed system makes two calls where the monolith makes one,
    #      so it has to buy something with that.
    #   c. What can each specialist be forbidden to do, now that it only
    #      handles one kind of message? Could the monolith be given the same
    #      instruction? That question is the real argument for routing.
    #   d. Would you ship the router, on what evidence, and what would
    #      change your mind? At twenty four queries the accuracy difference
    #      is probably inside the noise, and saying so is worth more than
    #      claiming a win.

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
