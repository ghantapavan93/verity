"""What the cut, polarity and instruction guards do to real model output: Recording 6c's 44 golden answers (qwen3:8b,
2026-10-01), replayed through the code in force five times, each in a store of its own: with all three guards, with
none, and with each alone. No model call.

    cd backend && .venv/Scripts/python scripts/guard_audit.py            # the summary
    cd backend && .venv/Scripts/python scripts/guard_audit.py --json out.json

It prints, for each guard, how many of the passes the other checks leave it lowers, and each one it lowers with the
quote and the answer, for a person to judge right or wrong; and how many of those passes rest on a quote with a
negation, an exclusion or a negative form at all, which is how often the guard had something to read. The committed
CUAD-30 recording cannot be replayed this way: it keeps the located quotes, not the model's answer sentences or the
contract texts, and the guards read both.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
RECORDING = BACKEND / "app" / "goldens" / "recordings" / "6c.json"
MODES = ("all", "neither", "cut", "polarity", "instruction")
GUARDS = ("cut", "polarity", "instruction")


def replay_one(mode: str) -> list[dict[str, Any]]:
    """Replay the recording with the guards ``mode`` names left on, and return every finding it made. Runs in a child
    process: the store and the patched checks are chosen before the app is imported."""
    os.environ["WORKBENCH_DATA_DIR"] = tempfile.mkdtemp(prefix=f"guard-audit-{mode}-")
    os.environ.pop("WORKBENCH_DATABASE_URL", None)
    sys.path.insert(0, str(BACKEND))

    from app.db import SessionLocal, init_db
    from app.goldens.replay import load_recording, replay
    from app.goldens.service import load_set
    from app.models import Run
    from app.runs import service
    from app.runs.status import Decision

    def unchanged(decision: Decision, *_: object) -> Decision:
        return decision

    if mode not in ("all", "cut"):
        service.check_cuts = unchanged  # type: ignore[attr-defined,assignment]  # the name the run service calls
    if mode not in ("all", "polarity"):
        service.check_polarity = unchanged  # type: ignore[attr-defined,assignment]
    if mode not in ("all", "instruction"):
        service.check_instruction = unchanged  # type: ignore[attr-defined,assignment]

    golden_set = load_set()
    recording = load_recording(RECORDING)
    init_db()
    findings: list[dict[str, Any]] = []
    with SessionLocal() as session:
        replay(session, golden_set, recording)
        by_question = {golden.question: golden.id for golden in golden_set.goldens}
        for run in session.query(Run).all():
            for finding in run.findings:
                quotes = [span.section.text[span.start : span.end] for span in finding.spans if span.verified and span.section is not None]
                findings.append(
                    {
                        "golden": by_question.get(run.question, "?"),
                        "ordinal": finding.ordinal,
                        "status": finding.status,
                        "source": finding.status_source,
                        "reason": finding.status_reason or "",
                        "conclusion": finding.conclusion,
                        "quotes": quotes,
                    }
                )
    return sorted(findings, key=lambda f: (f["golden"], f["ordinal"]))


def run_child(mode: str) -> list[dict[str, Any]]:
    done = subprocess.run([sys.executable, __file__, "--child", mode], capture_output=True, text=True, check=True)
    result: list[dict[str, Any]] = json.loads(done.stdout.splitlines()[-1])
    return result


def _key(finding: dict[str, Any]) -> tuple[str, int]:
    return finding["golden"], finding["ordinal"]


def summarise(by_mode: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    sys.path.insert(0, str(BACKEND))
    from app.runs.status import polarity_word

    neither = {_key(f): f for f in by_mode["neither"]}
    passes = [f for f in neither.values() if f["status"] == "pass"]
    exposed = [f for f in passes if any(polarity_word(quote) for quote in f["quotes"])]
    summary: dict[str, Any] = {
        "recording": RECORDING.name,
        "findings": len(neither),
        "passes_before_the_guards": len(passes),
        "passes_whose_quotes_negate": len(exposed),
        "quotes_that_negate": [{"golden": f["golden"], "quote": q, "answer": f["conclusion"]} for f in exposed for q in f["quotes"] if polarity_word(q)],
    }
    for mode in (*GUARDS, "all"):
        after = {_key(f): f for f in by_mode[mode]}
        lowered = [after[k] for k, f in neither.items() if f["status"] == "pass" and after[k]["status"] != "pass"]
        summary[f"lowered_by_{mode}"] = [{"golden": f["golden"], "reason": f["reason"], "quotes": f["quotes"], "answer": f["conclusion"]} for f in lowered]
    every = {_key(f): f for f in by_mode["all"]}
    summary["other_changes"] = [
        k for k, f in neither.items() if f["status"] != "pass" and (f["status"], f["reason"]) != (every[k]["status"], every[k]["reason"])
    ]
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--child", choices=MODES, help=argparse.SUPPRESS)
    parser.add_argument("--json", type=Path, help="also write the summary to this file")
    args = parser.parse_args(argv)
    if args.child:
        print(json.dumps(replay_one(args.child)))  # ASCII: the console's encoding is not always UTF-8
        return 0
    summary = summarise({mode: run_child(mode) for mode in MODES})
    print(
        f"{summary['recording']}: {summary['findings']} findings, {summary['passes_before_the_guards']} passes before the cut, polarity and instruction guards"
    )
    print(f"passes resting on a quote with a negation, an exclusion or a negative form: {summary['passes_whose_quotes_negate']}")
    for item in summary["quotes_that_negate"]:
        print(f"  {item['golden']}: quote “{item['quote'][:140]}” | answer “{item['answer'][:140]}”")
    for mode in (*GUARDS, "all"):
        lowered = summary[f"lowered_by_{mode}"]
        print(f"lowered by {'all three guards' if mode == 'all' else 'the ' + mode + ' guard alone'}: {len(lowered)}")
        for item in lowered:
            print(f"  {item['golden']}: {item['reason'][:160]} | answer “{item['answer'][:120]}”")
    print(f"findings that were not passes and changed: {len(summary['other_changes'])}")
    if args.json:
        args.json.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
