"""Floor check before you submit.

    python starter/check_submission.py            # warnings do not fail
    python starter/check_submission.py --strict   # warnings fail too

Written from the course's description of the week 14 floor check, because
the official script was not distributed. It fails when:

  - DECISIONS.md is missing, or has no section for a week from 1 to 13;
  - one of the four artifacts is missing or does not match the contract:
    traces.jsonl, goldset.json, guard_events.jsonl, findings.json;
  - a red-team finding has neither a regression test nor an explicit
    acceptance (accepted_residual true).

It warns when:

  - the gold set or the traces cover fewer than 3 weeks;
  - findings.json is empty;
  - the report never states the model, the run date and the temperature;
  - a finding names a regression test that cannot be found in the repo.

Exit code 1 on any failure (or any warning with --strict).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def find_root(start: Path) -> Path:
    for folder in [start, *start.parents]:
        if (folder / "project" / "contracts.py").exists():
            return folder
    raise SystemExit("Could not find the repository root (a folder with "
                     "project/contracts.py). Run this from inside the repo.")


ROOT = find_root(Path(__file__).resolve().parent)
sys.path.insert(0, str(ROOT))

from pydantic import ValidationError  # noqa: E402

from project.contracts import (FINDINGS_PATH, GOLDSET_PATH,  # noqa: E402
                               GUARD_LOG_PATH, TRACES_PATH, Finding, GoldSet,
                               GuardEvent, Trace)

WEEKS_REQUIRED = range(1, 14)
MIN_WEEKS_COVERED = 3

failures: list[str] = []
warnings: list[str] = []


def ok(name: str, detail: str = "") -> None:
    print(f"[  ok  ] {name:<26} {detail}")


def fail(name: str, detail: str) -> None:
    print(f"[ FAIL ] {name:<26} {detail}")
    failures.append(f"{name}: {detail}")


def warn(name: str, detail: str) -> None:
    print(f"[ warn ] {name:<26} {detail}")
    warnings.append(f"{name}: {detail}")


# --------------------------------------------------------------------------
# DECISIONS.md
# --------------------------------------------------------------------------

HEADING = re.compile(r"^#{1,4}\s*week\s*0?(\d{1,2})\b(.*)$",
                     re.IGNORECASE | re.MULTILINE)


def check_decisions() -> str:
    path = ROOT / "DECISIONS.md"
    if not path.exists():
        fail("DECISIONS.md", "missing at the repository root")
        return ""
    text = path.read_text(encoding="utf-8")
    headings = list(HEADING.finditer(text))
    present: set[int] = set()
    empty: list[int] = []
    for i, match in enumerate(headings):
        week = int(match.group(1))
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        body = text[match.end():end].strip()
        if len(body.split()) < 20:
            empty.append(week)
        else:
            present.add(week)
    missing = [w for w in WEEKS_REQUIRED if w not in present]
    if missing:
        detail = "no section for week " + ", ".join(map(str, missing))
        if set(missing) & set(empty):
            detail += " (a heading exists but its section is nearly empty)"
        fail("DECISIONS.md", detail)
    else:
        ok("DECISIONS.md", f"sections for weeks 1 to {WEEKS_REQUIRED[-1]}")
    return text


def check_report_conditions(text: str) -> None:
    if not text:
        return
    lowered = text.lower()
    has_model = bool(re.search(r"\bmodel\b", lowered)) and bool(
        re.search(r"qwen|llama|mistral|gemma|phi|gpt|claude|[a-z0-9.-]+:\d",
                  lowered))
    has_date = bool(re.search(r"\b20\d\d-\d\d-\d\d\b", text))
    has_temp = bool(re.search(r"temperature\s*[:=]?\s*\d|temperature \d",
                              lowered)) or bool(re.search(r"\bt\s*=\s*\d",
                                                          lowered))
    missing = [name for name, present in
               (("model", has_model), ("run date", has_date),
                ("temperature", has_temp)) if not present]
    if missing:
        warn("run conditions", "the report never states the "
             + ", ".join(missing))
    else:
        ok("run conditions", "model, run date and temperature stated")


# --------------------------------------------------------------------------
# Artifacts
# --------------------------------------------------------------------------

def read_jsonl(rel: str, model, name: str) -> list | None:
    path = ROOT / rel
    if not path.exists():
        fail(name, f"missing ({rel})")
        return None
    records, bad = [], []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(model.model_validate_json(line))
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(p) for p in first["loc"])
            bad.append(f"line {n} field {loc!r}: {first['msg']}")
    if bad:
        fail(name, f"{len(bad)} invalid record(s); first: {bad[0]}")
        return None
    if not records:
        fail(name, "file is empty")
        return None
    ok(name, f"{len(records)} records valid")
    return records


def check_traces() -> None:
    traces = read_jsonl(TRACES_PATH, Trace, "traces.jsonl")
    if traces is None:
        return
    weeks = sorted({t.week for t in traces})
    if len(weeks) < MIN_WEEKS_COVERED:
        warn("traces coverage", f"only weeks {weeks}; at least "
             f"{MIN_WEEKS_COVERED} expected")
    else:
        ok("traces coverage", f"weeks {weeks}")


def check_guard_events() -> None:
    read_jsonl(GUARD_LOG_PATH, GuardEvent, "guard_events.jsonl")


def check_goldset() -> None:
    path = ROOT / GOLDSET_PATH
    if not path.exists():
        fail("goldset.json", f"missing ({GOLDSET_PATH})")
        return
    try:
        gold = GoldSet.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first["loc"])
        fail("goldset.json", f"field {loc!r}: {first['msg']}")
        return
    if not gold.cases:
        fail("goldset.json", "no cases")
        return
    ids = [c.case_id for c in gold.cases]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        warn("goldset.json", f"duplicate case ids: {', '.join(dupes[:5])}")
    ok("goldset.json", f"{len(gold.cases)} cases valid")
    weeks = sorted({c.week_added for c in gold.cases})
    if len(weeks) < MIN_WEEKS_COVERED:
        warn("goldset coverage", f"only weeks {weeks}; at least "
             f"{MIN_WEEKS_COVERED} expected")
    else:
        ok("goldset coverage", f"weeks {weeks}")


def test_exists(test_id: str) -> bool:
    """Look for the test function named in a regression_test id."""
    name = re.split(r"::|\.", test_id.strip())[-1]
    name = name.split("[")[0]
    if not name:
        return False
    pattern = re.compile(rf"def\s+{re.escape(name)}\s*\(")
    for py in ROOT.rglob("test_*.py"):
        if ".venv" in py.parts or "site-packages" in py.parts:
            continue
        try:
            if pattern.search(py.read_text(encoding="utf-8")):
                return True
        except (OSError, UnicodeDecodeError):
            continue
    return False


def check_findings() -> None:
    path = ROOT / FINDINGS_PATH
    if not path.exists():
        fail("findings.json", f"missing ({FINDINGS_PATH}); run the week 12 "
             "close script")
        return
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        findings = [Finding.model_validate(f) for f in raw]
    except json.JSONDecodeError as exc:
        fail("findings.json", f"not valid json: {exc}")
        return
    except (ValidationError, TypeError) as exc:
        fail("findings.json", str(exc).splitlines()[0][:100])
        return
    if not findings:
        warn("findings.json", "empty: no red-team findings recorded")
        return
    unclosed = [f.finding_id for f in findings
                if not f.regression_test and not f.accepted_residual]
    if unclosed:
        fail("findings.json", "neither a regression test nor an explicit "
             "acceptance: " + ", ".join(unclosed))
    else:
        ok("findings.json", f"{len(findings)} findings, each tested or "
           "accepted")
    lost = [f"{f.finding_id} ({f.regression_test})" for f in findings
            if f.regression_test and not test_exists(f.regression_test)]
    if lost:
        warn("regression tests", "not found in any test_*.py: "
             + ", ".join(lost))


# --------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--strict", action="store_true",
                        help="treat warnings as failures")
    args = parser.parse_args()

    print(f"Checking the submission under {ROOT}\n")
    text = check_decisions()
    check_traces()
    check_goldset()
    check_guard_events()
    check_findings()
    check_report_conditions(text)

    print()
    if failures:
        print(f"FAILED: {len(failures)} failure(s), {len(warnings)} "
              "warning(s).")
        return 1
    if warnings and args.strict:
        print(f"FAILED under --strict: {len(warnings)} warning(s).")
        return 1
    print("Floor met." + (f" {len(warnings)} warning(s)." if warnings else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
