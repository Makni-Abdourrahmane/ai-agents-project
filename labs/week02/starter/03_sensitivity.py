"""Block 4. Change one thing nobody would flag in review, and measure it.

    python 03_sensitivity.py --variant role --replay
    python 03_sensitivity.py --variant english_only

Fifteen minutes, one variant per group, so that the plenary has four results
instead of one. Your instructor will assign you one.

The point of this block is not which variant wins. It is that a change no
reviewer would comment on moves a measured number, which is why a prompt is
a versioned artifact and why "I improved the prompt" is not a claim anybody
should accept without a table.

One TODO marker.
"""

from __future__ import annotations

import argparse

from documents import DOCS, GOLD
import json

import extractor
from extractor import SYSTEM_ZERO_SHOT, get_client, run_variant
from documents import EXAMPLE_POOL
from scoring import compare

from project.trace import write_json

VARIANTS = ("baseline", "role", "reordered", "no_delimiter", "english_only")


# --------------------------------------------------------------------------
# TODO 8. Build one variant and measure it against your few-shot baseline.
# --------------------------------------------------------------------------

def build_system(variant: str) -> str:
    """Return the system prompt for one variant.

    Start from your few-shot prompt from block 3, and change exactly one
    thing. Not two. The whole value of this block is that only one thing
    moved.

    baseline       your few-shot prompt from block 3, unchanged
    role           prepend "You are a senior service desk analyst." and
                   nothing else. On a task with closed label sets and a
                   schema, a persona usually buys close to nothing and costs
                   tokens on every call. If you find otherwise, that is a
                   genuinely interesting result worth reporting.
    reordered      the same examples in a different order. Nothing about the
                   task changed. Predict the effect before you run it, then
                   write down whether you were right.
    no_delimiter   remove whatever separates the document from the
                   instruction. Watch what happens on the longer messages.
                   This one is a preview of week 12: if the model cannot
                   tell your instruction from the data, neither can your
                   defenses.
    english_only   replace your non-English examples with English ones,
                   keeping the same count. Then read the score per language
                   as well as overall. Be careful here: the story you expect
                   is that non-English documents suffer, and the corpus has
                   five, three, and two documents per language, which is not
                   enough to support that claim even if the numbers point
                   that way. Report what moved, and say what sample would be
                   needed to attribute it. Week 13 asks who a system works
                   for, and this is what it costs to answer with evidence.
    """
    pool = {doc.id: (doc, gold) for doc, gold in EXAMPLE_POOL}

    def block(examples) -> str:
        parts = ["Examples. Quotes are short spans copied exactly from the message."]
        for text, gold, quote in examples:
            assert quote in text, f"example quote is not verbatim: {quote!r}"
            record = {"category": gold.category, "urgency": gold.urgency,
                      "due_date": gold.due_date, "quote": quote}
            parts.append(f"Message: {text}\nRecord: "
                         f"{json.dumps(record, ensure_ascii=False)}")
        return "\n\n".join(parts) + "\n"

    def from_pool(pairs):
        return [(pool[i][0].text, pool[i][1], q) for i, q in pairs]

    # The same four examples, in the same order, as block 3.
    baseline_examples = from_pool([
        ("EX-03", "Ersatz waere bis zum 20/09/2026 gut."),
        ("EX-01", "I can still get in through the main door, so it is not blocking me."),
        ("EX-04", "For information only"),
        ("EX-02", "Intervention immediate necessaire."),
    ])
    baseline = SYSTEM_ZERO_SHOT + "\n" + block(baseline_examples)

    if variant in ("baseline", "no_delimiter"):
        # no_delimiter keeps the prompt text identical; what changes is where
        # the document goes (see patch_no_delimiter below).
        return baseline
    if variant == "role":
        return "You are a senior service desk analyst.\n" + baseline
    if variant == "reordered":
        reordered = [baseline_examples[i] for i in (3, 2, 1, 0)]
        return SYSTEM_ZERO_SHOT + "\n" + block(reordered)
    if variant == "english_only":
        # Same count (4). The pool has only three English messages, and none
        # is hardware with a calendar date, so EX-03 is replaced by an English
        # translation of itself with the same gold record. EX-02 (fr,
        # facilities urgent) is replaced by EX-06 (en, facilities urgent).
        ex03_doc, ex03_gold = pool["EX-03"]
        ex03_en = ("The laptop from the meeting room no longer charges, the "
                   "power supply is probably faulty. A replacement by "
                   "20/09/2026 would be good.")
        english = [
            (ex03_en, ex03_gold, "A replacement by 20/09/2026 would be good."),
            baseline_examples[1],
            baseline_examples[2],
            (pool["EX-06"][0].text, pool["EX-06"][1],
             "This is getting worse by the hour."),
        ]
        return SYSTEM_ZERO_SHOT + "\n" + block(english)
    raise ValueError(f"unknown variant {variant!r}")


def patch_no_delimiter() -> None:
    """Put the instruction and the document in ONE user message.

    In this lab the thing separating the document from the instruction is
    the system/user split in extractor.build_messages, so that is the
    delimiter removed. Only this script is affected.
    """
    def one_message(system: str, document_text: str) -> list[dict]:
        return [{"role": "user", "content": system + "\n" + document_text}]
    extractor.build_messages = one_message


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", choices=VARIANTS, required=True)
    ap.add_argument("--replay", action="store_true")
    args = ap.parse_args()

    client = get_client(args.replay)

    base = run_variant(client, build_system("baseline"), "baseline",
                       DOCS, GOLD)[0]
    if args.variant == "baseline":
        return 0
    if args.variant == "no_delimiter":
        patch_no_delimiter()
    other = run_variant(client, build_system(args.variant), args.variant,
                        DOCS, GOLD)[0]

    print(compare(base, other, "baseline", args.variant))

    # Per language, which is where the english_only variant shows its hand
    # and where an overall average would have hidden it entirely.
    for lang in ("en", "fr", "de"):
        ids = {d.id for d in DOCS if d.lang == lang}
        n = len(ids)
        print(f"  {lang}: {n} documents"
              f"   baseline field errors "
              f"{sum(1 for f in base.failures if f[0] in ids)}"
              f"   {args.variant} field errors "
              f"{sum(1 for f in other.failures if f[0] in ids)}")

    write_json(f"artifacts/week02_sensitivity_{args.variant}.json", {
        "variant": args.variant,
        "baseline_hits": base.hits, "variant_hits": other.hits,
    })

    # Write in DECISIONS.md: what you changed, what moved, and by how much.
    # If nothing moved, say so. A variant that changes nothing measurable is
    # a real result and it is worth reporting, because it tells the room
    # which knobs are worth arguing about and which are superstition.

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
