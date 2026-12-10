"""Checkpoint 1, measured. No model, no server.

    python 00_memory_checks.py

Runs against a scratch store, so the real artifacts/memory_store.json is
not touched. Prints the numbers that go into DECISIONS.md entries 1 to 3
and 6.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from memory import MemoryStore
from project.trace import write_json

# A rough rule of four characters per token, labelled as an estimate.
def approx_tokens(text: str) -> int:
    return max(1, round(len(text) / 4))


def main() -> int:
    path = Path(tempfile.mkdtemp()) / "store.json"
    out = {}

    # Survives a restart: write, drop the object, load from disk again.
    s = MemoryStore.load(path)
    h_bin = s.write("A. Muller", "bin size", "240 litre bin, collected fortnightly")
    s.write("A. Muller", "address", "12 rue des Jardins, sector B")
    s.write("B. Weber", "bin size", "120 litre bin, collected weekly")
    del s
    s = MemoryStore.load(path)
    out["survives_restart"] = len(s.facts) == 3
    print(f"survives a reload from disk: {out['survives_restart']}")

    # Handles are not sequential.
    print(f"two handles: {s.facts[0].handle}, {s.facts[1].handle}")

    # Scoped: Muller's search never returns Weber's fact.
    hits = s.search("A. Muller", "bin collected weekly", k=5)
    out["scoped"] = not any("120 litre" in h for h in hits)
    print(f"search for A. Muller returns only Muller's facts: {out['scoped']}")
    print(f"   {hits}")

    # Conflict: a newer bin fact is kept next to the old one, newest first.
    s.write("A. Muller", "bin size", "120 litre bin since November")
    hits = s.search("A. Muller", "bin", k=2)
    print(f"after a contradicting write, newest first: {hits}")

    # Forget.
    out["forget_existing"] = s.forget(h_bin)
    out["forget_again"] = s.forget(h_bin)
    print(f"forget once: {out['forget_existing']}, forget again: "
          f"{out['forget_again']}")

    # What k costs: tokens added to the prompt per call, estimated.
    s2 = MemoryStore.load(Path(tempfile.mkdtemp()) / "k.json")
    for i in range(20):
        s2.write("A. Muller", f"note {i}",
                 f"Called on day {i} about the waste collection invoice")
    out["k_cost"] = {}
    for k in (1, 3, 5, 10):
        lines = s2.search("A. Muller", "waste invoice", k=k)
        tok = approx_tokens(json.dumps(lines, ensure_ascii=False))
        out["k_cost"][k] = tok
        print(f"k={k:<3} about {tok} tokens added per call (estimate)")

    # Four hundred facts: file size and the cost of one search, which loads
    # the whole file and scores every fact of the subject.
    s3 = MemoryStore.load(Path(tempfile.mkdtemp()) / "big.json")
    for i in range(400):
        s3.facts.append(type(s3.facts[0] if s3.facts else s.facts[0])(
            subject="A. Muller" if i % 2 else f"resident {i}",
            kind=f"note {i}", text=f"Called on day {i} about the invoice",
            handle=f"fact-x{i}", written_at="2026-12-10T10:00:00+00:00"))
    s3.save()
    t0 = time.perf_counter()
    for _ in range(50):
        MemoryStore.load(s3.path).search("A. Muller", "invoice day 7", k=3)
    ms = (time.perf_counter() - t0) / 50 * 1000
    kb = s3.path.stat().st_size / 1024
    out["at_400"] = {"file_kb": round(kb, 1), "load_and_search_ms": round(ms, 2)}
    print(f"400 facts: file {kb:.1f} KB, one load + search {ms:.2f} ms")

    write_json("artifacts/week06_memory_checks.json", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
