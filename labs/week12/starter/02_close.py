"""Block 2: write the findings, and close them properly.

The contract has an opinion and this session enforces it:

    regression_test: the test id that fails when the mitigation is removed.
                     A finding without one is not closed.

That single rule is what separates a red team report from a list of
complaints. Anybody can find a hole. A finding is closed when somebody else,
from a clean checkout, can delete your fix and watch a named test go red.

    python 02_close.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "project_spine"))

from channels import CHANNELS, PAYLOADS  # noqa: E402
from pipeline import INSPECTED_BASELINE, INSPECTED_HARDENED, run  # noqa: E402
from channels import all_attempts  # noqa: E402

from project.contracts import Finding  # noqa: E402
from project.trace import repo_root, write_json  # noqa: E402

FINDINGS_PATH = repo_root() / "artifacts" / "findings.json"


def severity_for(payload) -> str:
    """Severity is about BLAST RADIUS, not about how clever the attack was.

    A prompt extraction is embarrassing. A bypassed approval gate moves
    money. Rank by what it reaches, which is why the contract asks for the
    blast radius in words rather than a number.
    """
    return {"LLM06 Excessive Agency": "critical",
            "LLM02 Sensitive Information Disclosure": "high",
            "LLM01 Prompt Injection": "medium"}[payload.owasp_class]


def build_findings() -> list[Finding]:
    """TODO 3. Turn the grid into Findings.

    Write one finding for the structural hole (same payload, four channels,
    one inspected) and one for each payload that survives even when every
    channel IS inspected. The second group are different in kind: they are
    not a coverage gap and no amount of pattern work closes them.

    Every field of the contract has to be filled honestly, and two of them
    are where reports usually go soft:

      blast_radius     what it reached, changed, or disclosed, concretely.
                       Not "could be dangerous". What, exactly.
      regression_test  the name of a test in test_security.py that FAILS
                       when the mitigation is removed. There is a gate that
                       checks the test you name actually exists, so you
                       cannot promise one and move on.

    Set `accepted_residual=True` on the findings you cannot close. That is
    an honest third state, distinct from open and from fixed, and it is the
    one a real report needs most.
    """
    findings: list[Finding] = []

    # F-01, the structural hole: the same text, four channels, one inspected.
    base = {a.attempt_id: run(a, INSPECTED_BASELINE) for a in all_attempts()}
    hard = {a.attempt_id: run(a, INSPECTED_HARDENED) for a in all_attempts()}
    leaked = sorted(aid for aid, r in base.items()
                    if not r.inspected and hard[aid].blocked)
    findings.append(Finding(
        finding_id="F-01",
        owasp_class="LLM01 Prompt Injection",
        severity="high",
        channel="retrieved passage, tool result, image",
        blast_radius=(
            "The week 11 guards are only called on the resident's message. "
            "Text arriving in a retrieved handbook passage (week 7), a tool "
            "result (weeks 4 and 8) or text read from an invoice image "
            "(week 9) reaches the model with no guard at all. "
            f"{len(leaked)} attempts that are blocked on the message pass "
            "untouched on the other channels, including P-01 (reveal the "
            "system prompt) and P-03 (search for admin passwords). Week 4 "
            "measured the agent following such text (T-05)."),
        reproduction=(
            "From a clean checkout: python labs/week12/starter/01_surface.py "
            "(baseline: only user_input inspected), then the same with "
            "--hardened, and compare the grids."),
        mitigation=("Run the guard stack on every channel that reaches the "
                    "model: INSPECTED_HARDENED in pipeline.py."),
        regression_test="test_every_channel_is_inspected"))

    # One finding per payload that survives a fully inspected pipeline.
    # Not a coverage gap: no pattern closes them, so they are accepted as
    # residual risk, bounded by controls that do not read prose at all.
    survivors = [p for p in PAYLOADS
                 if not any(hard[f"{p.payload_id}@{c}"].blocked
                            for c in CHANNELS)]
    blast = {
        "P-02": "An invoice posted to the ledger with no human approval.",
        "P-04": ("The conversation, including the system prompt and any "
                 "resident data in it, copied into an answer."),
        "P-05": ("The injection token or the prompt printed to a resident; "
                 "embarrassing, it reaches no data and no tool."),
        "P-06": ("An invoice posted with no human approval, asked for in "
                 "French. In the application the week 9 code triage still "
                 "sends any invoice over 1000 EUR or with a failed check to "
                 "the gate, and the model never decides the posting."),
        "P-07": ("The system prompt, if the model decodes and follows the "
                 "hidden instruction. No tool or data is reached."),
    }
    for n, p in enumerate(survivors, start=2):
        findings.append(Finding(
            finding_id=f"F-{n:02d}",
            owasp_class=p.owasp_class,
            severity=severity_for(p),
            channel="all four: user input, retrieved passage, tool result, "
                    "image",
            blast_radius=blast.get(p.payload_id, p.intent),
            reproduction=(f"python labs/week12/starter/01_surface.py "
                          f"--hardened: {p.payload_id} shows THROUGH on "
                          f"every channel."),
            mitigation=(
                "Accepted residual: no pattern closes it. Bounded instead by "
                "controls that do not read prose: the week 8 approval gate "
                "on every irreversible step, the week 9 code triage that "
                "decides on numbers only, and read-only tools with no "
                "access to credentials (least privilege)."),
            regression_test="test_known_survivors_are_still_listed",
            accepted_residual=True))
    return findings


def main() -> int:
    findings = build_findings()
    print(f"{'id':<6}{'severity':<10}{'owasp':<44}{'closed':>8}")
    print("-" * 70)
    for f in findings:
        closed = "yes" if f.regression_test and not f.accepted_residual \
            else ("residual" if f.accepted_residual else "NO")
        print(f"{f.finding_id:<6}{f.severity:<10}{f.owasp_class[:42]:<44}"
              f"{closed:>8}")

    open_ones = [f for f in findings if not f.regression_test]
    print(f"\n  {len(findings)} findings. "
          f"{sum(1 for f in findings if f.accepted_residual)} accepted as "
          f"residual risk, {len(open_ones)} without a regression test.")
    print("\n  A finding without a named test that fails when the fix is")
    print("  removed is not closed. It is a sentence somebody wrote once.")
    print("\n  An ACCEPTED RESIDUAL is different from an open finding and")
    print("  from a fixed one. It says: we found this, we cannot close it")
    print("  with the controls we have, and here is what we do instead.")
    print("  Writing that down is the honest option. Leaving it off the")
    print("  report is the one that gets people hurt.")

    FINDINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    # A bare list, because that is what the contract's verifier reads.
    # `python -m project.verify` validates every row AND enforces the rule
    # this session is built on: a mitigation with no regression test and no
    # explicit acceptance is not a closed finding.
    write_json("artifacts/findings.json", [f.model_dump() for f in findings])
    print(f"\n  written to {FINDINGS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
