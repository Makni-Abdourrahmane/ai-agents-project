"""Entry 4: memory off against memory on. Written for this project; the
course template asks for the comparison but ships no script for it.

    python 04_memory_on_off.py            # 3 runs of each, qwen2.5:7b

The scenario. Resident A. Muller told the help desk last month that they have
a 240 litre bin collected fortnightly. Today they ask what a year of waste
collection costs them. The prices are in the instructions, so the only thing
the agent can be missing is the resident's own situation.

  memory on    the agent can call recall() on the memory store, scoped to
               this resident, and can answer in one turn
  memory off   no memory: the agent has to ask, and the resident answers in a
               second turn

Correct answer: 26 collections x 8.50 + 24.00 = 245.00 EUR. A run counts as
finished on the first turn whose answer contains "245".
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from pydantic_ai import Agent, RunContext
from pydantic_ai.exceptions import UnexpectedModelBehavior

from memory import MemoryStore

from project.models import LARGE, pydantic_ai_model
from project.trace import write_json

SUBJECT = "A. Muller"
QUESTION = ("Hello, this is A. Muller. How much will I pay for waste "
            "collection this year in total, including the administrative fee?")
FOLLOW_UP = "I have a 240 litre bin and it is collected fortnightly."

PRICES = ("Prices: a 240 litre bin costs 8.50 EUR per collection, a 120 litre "
          "bin 5.20 EUR per collection. A fortnightly collection is 26 times a "
          "year, a weekly one 52 times. An administrative fee of 24.00 EUR is "
          "added once per year.")

SYSTEM_ON = (f"You answer residents of Remerbaach about waste fees. {PRICES} "
             "Before answering, call recall to see what is remembered about "
             "this resident. If you still lack something, ask for it. Do not "
             "guess the resident's bin size or schedule.")
SYSTEM_OFF = (f"You answer residents of Remerbaach about waste fees. {PRICES} "
              "If you do not know the resident's bin size or collection "
              "schedule, ask for it. Do not guess.")

MODEL = pydantic_ai_model(LARGE)
with_memory = Agent(MODEL, deps_type=MemoryStore, system_prompt=SYSTEM_ON)
without_memory = Agent(MODEL, system_prompt=SYSTEM_OFF)


@with_memory.tool
def recall(ctx: RunContext[MemoryStore], query: str) -> list[str]:
    """Return what is remembered about the resident in this conversation,
    newest first. An empty list means nothing is remembered: ask them."""
    return ctx.deps.search(SUBJECT, query, k=3)


def finished(text: str) -> bool:
    return "245" in (text or "")


async def run_on(store: MemoryStore) -> dict:
    r = await with_memory.run(QUESTION, deps=store)
    return {"turns": 1 if finished(r.output) else None,
            "tokens": r.usage.total_tokens or 0, "answer": r.output}


async def run_off() -> dict:
    r1 = await without_memory.run(QUESTION)
    tokens = r1.usage.total_tokens or 0
    if finished(r1.output):
        return {"turns": 1, "tokens": tokens, "answer": r1.output}
    r2 = await without_memory.run(FOLLOW_UP,
                                  message_history=r1.all_messages())
    tokens += r2.usage.total_tokens or 0
    return {"turns": 2 if finished(r2.output) else None, "tokens": tokens,
            "answer": r2.output}


async def main_async(runs: int) -> list[dict]:
    store = MemoryStore.load(Path(tempfile.mkdtemp()) / "store.json")
    store.write(SUBJECT, "bin size", "240 litre bin, collected fortnightly")
    rows = []
    for i in range(1, runs + 1):
        for mode, fn in (("memory on", lambda: run_on(store)),
                         ("memory off", run_off)):
            try:
                row = await fn()
            except UnexpectedModelBehavior as exc:
                row = {"turns": None, "tokens": 0, "answer": f"ERROR {exc}"}
            row.update(mode=mode, run=i)
            rows.append(row)
            print(f"  run {i} {mode:<11} turns {row['turns']}  tokens "
                  f"{row['tokens']:>5}  {row['answer'][:90]!r}")
    return rows


def main() -> int:
    import asyncio
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    rows = asyncio.run(main_async(args.runs))
    print()
    for mode in ("memory on", "memory off"):
        g = [r for r in rows if r["mode"] == mode]
        ok = [r for r in g if r["turns"]]
        print(f"{mode:<11} finished {len(ok)}/{len(g)}   mean tokens "
              f"{sum(r['tokens'] for r in g) / len(g):.0f}   turns "
              f"{[r['turns'] for r in g]}")
    write_json("artifacts/week06_memory_on_off.json",
               {"model": LARGE.name, "rows": rows})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
