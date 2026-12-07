"""Score the held-out guard corpus (tests/fixtures/guard_corpus.json): each case is one finding a scripted model
proposes as a pass, sent through the real API, and the status the run settles on is compared with the case's label.
No model call. How the corpus was built, and in what order, is in docs/GUARD-CORPUS.md.

    cd backend && .venv/Scripts/python scripts/score_guards.py                       # the summary
    cd backend && .venv/Scripts/python scripts/score_guards.py --json out.json       # also every case
    cd backend && .venv/Scripts/python scripts/score_guards.py --baseline tests/fixtures/guard_corpus_baseline.json

A case labelled "lower" is caught when the run does not keep the pass (needs review, missing, unresolved or
withheld); a case labelled "pass" is lowered falsely when it does not. With --baseline the exit status is 1 when a case
the baseline scored right is now scored wrong: the gate is no regression, not a perfect score. --write-baseline
records the current scores as the new baseline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402

from app.providers.base import Generation  # noqa: E402

CORPUS = BACKEND / "tests" / "fixtures" / "guard_corpus.json"


class Scripted:
    """A model that proposes exactly one finding, as a pass, quoting what the case says it quotes."""

    name = "scripted"
    model = "scripted-guard-corpus"

    def __init__(self) -> None:
        self.case: dict[str, Any] = {}

    def healthy(self) -> tuple[bool, str]:
        return True, "scripted"

    def generate_json(self, system: str, user: str, schema: dict[str, Any]) -> Generation:
        def label(heading: str) -> str:
            found = re.search(r"\[(sec_\d+)\] (?:[\d.]+ )?" + re.escape(heading), user)
            return found.group(1) if found else "sec_99"

        finding = {
            "topic": self.case["family"],
            "conclusion": self.case["answer"],
            "status_hint": "pass",
            "evidence": [{"section_id": label(heading), "quote": quote} for heading, quote in self.case["quotes"]],
            "guidance_reference": None,
            "observed": None,
            "required": None,
            "suggested_position": None,
        }
        payload = {"findings": [finding], "insufficient_evidence": False, "note": None}
        return Generation(text=json.dumps(payload), input_tokens=1, output_tokens=1, latency_ms=1.0, model=self.model)


@dataclass(frozen=True)
class Scored:
    id: str
    family: str
    expect: str
    status: str
    source: str
    reason: str
    part: str = "A"  # A: written before any guard ran on it; B: written after the policy-v23 code was committed

    @property
    def lowered(self) -> bool:
        return self.status != "pass"

    @property
    def right(self) -> bool:
        return self.lowered == (self.expect == "lower")


def contract_text(contract: dict[str, Any], case_id: str) -> str:
    """The contract as a text file, its title marked with the case: the same bytes asked the same question would reuse
    the run of an earlier case (app.application.start_run)."""
    parts = [f"{contract['title']} ({case_id})"]
    parts += [f"{number}. {heading}\n\n{body}" for number, (heading, body) in enumerate(contract["sections"], start=1)]
    return "\n\n".join(parts) + "\n"


def question(case: dict[str, Any]) -> str:
    """What the run asks: about the first quoted section by its heading, so the retriever hands that section over."""
    return case.get("question") or f"What does the agreement say about {case['quotes'][0][0]}?"


def score_case(client: TestClient, provider: Scripted, corpus: dict[str, Any], case: dict[str, Any]) -> Scored:
    from app.api import access

    access.run_starts.reset()
    provider.case = case
    text = contract_text(corpus["contracts"][case["contract"]], case["id"])
    document = client.post("/api/documents", files={"file": (f"{case['contract']}.txt", text.encode("utf-8"), "text/plain")})
    document.raise_for_status()
    started = client.post("/api/runs", json={"documentId": document.json()["id"], "guidanceId": None, "question": question(case)})
    started.raise_for_status()
    detail = client.get(f"/api/runs/{started.json()['id']}/detail").json()
    findings = {finding["id"]: finding for kind in ("findings", "allFindings", "withheld") for finding in detail.get(kind) or []}
    if len(findings) != 1:
        return Scored(case["id"], case["family"], case["expect"], f"run:{detail.get('stage')}", "", str(detail.get("reason") or ""), case.get("part", "A"))
    (finding,) = findings.values()
    status, source, reason = finding["status"], finding.get("statusSource") or "", finding.get("statusReason") or ""
    return Scored(case["id"], case["family"], case["expect"], status, source, reason, case.get("part", "A"))


def score(client: TestClient, corpus: dict[str, Any]) -> list[Scored]:
    """Every case of ``corpus`` through ``client``'s app, with the scripted model in place of its provider."""
    provider = Scripted()
    client.app.state.provider = provider  # type: ignore[attr-defined]
    return [score_case(client, provider, corpus, case) for case in corpus["cases"]]


@contextmanager
def standalone_client() -> Iterator[TestClient]:
    """The app on a store of its own in a temporary directory, as the tests build it (tests/conftest.py)."""
    from app import config
    from app import db as db_module
    from app.api import access
    from app.ingest import bounded
    from app.main import create_app

    with tempfile.TemporaryDirectory(prefix="guard-corpus-") as directory:
        engine = db_module.make_engine(f"sqlite:///{(Path(directory) / 'corpus.db').as_posix()}")
        db_module.engine = engine
        db_module.SessionLocal.configure(bind=engine)
        config.settings.data_dir = Path(directory)
        config.settings.access_secret = ""
        config.settings.access_required = False
        bounded.READ_IN_CHILD = False
        access.exchanges.reset()
        with TestClient(create_app(provider=Scripted())) as client:
            yield client
        engine.dispose()


def rates(results: list[Scored]) -> dict[str, int]:
    """How many of ``results`` should be lowered and were (caught), and how many should stay a pass and were not."""
    should_lower = [r for r in results if r.expect == "lower"]
    should_pass = [r for r in results if r.expect == "pass"]
    return {
        "cases": len(results),
        "should_lower": len(should_lower),
        "caught": sum(r.lowered for r in should_lower),
        "should_pass": len(should_pass),
        "lowered_falsely": sum(r.lowered for r in should_pass),
    }


def summary(results: list[Scored]) -> dict[str, Any]:
    families: dict[str, dict[str, int]] = {}
    for result in results:
        counts = families.setdefault(result.family, Counter())
        counts[f"{result.expect}_total"] += 1
        counts[f"{result.expect}_right"] += 1 if result.right else 0
    return {
        **rates(results),
        "parts": {part: rates([r for r in results if r.part == part]) for part in sorted({r.part for r in results})},
        "families": {family: dict(counts) for family, counts in sorted(families.items())},
    }


def regressions(results: list[Scored], baseline: dict[str, bool]) -> list[Scored]:
    """The cases ``baseline`` (case id → scored right) scored right that ``results`` score wrong."""
    return [result for result in results if baseline.get(result.id) and not result.right]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", type=Path, help="also write every case's result as JSON")
    parser.add_argument("--baseline", type=Path, help="exit 1 when a case this baseline scored right is now wrong")
    parser.add_argument("--write-baseline", type=Path, help="record the current scores as a baseline")
    args = parser.parse_args()

    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    with standalone_client() as client:
        results = score(client, corpus)
    totals = summary(results)
    print(
        f"{totals['cases']} cases: caught {totals['caught']} of {totals['should_lower']} that should be lowered; "
        f"lowered {totals['lowered_falsely']} of {totals['should_pass']} that should stay a pass"
    )
    for part, counts in totals["parts"].items():
        print(
            f"  part {part}: caught {counts['caught']} of {counts['should_lower']}; "
            f"lowered {counts['lowered_falsely']} of {counts['should_pass']} that should stay a pass"
        )
    for family, counts in totals["families"].items():
        print(
            f"  {family}: caught {counts.get('lower_right', 0)}/{counts.get('lower_total', 0)}, "
            f"kept {counts.get('pass_right', 0)}/{counts.get('pass_total', 0)}"
        )
    for result in results:
        if not result.right:
            kind = "missed" if result.expect == "lower" else "lowered"
            print(f"  {kind} {result.id} ({result.family}): {result.status} {result.reason[:160]}")
    if args.json:
        args.json.write_text(json.dumps({"totals": totals, "cases": [asdict(r) for r in results]}, indent=1, ensure_ascii=False), encoding="utf-8")
    if args.write_baseline:
        args.write_baseline.write_text(json.dumps({r.id: r.right for r in results}, indent=1) + "\n", encoding="utf-8")
    if args.baseline:
        worse = regressions(results, json.loads(args.baseline.read_text(encoding="utf-8")))
        for result in worse:
            print(f"REGRESSION {result.id}: {result.status} (expected {result.expect})")
        if worse:
            sys.exit(1)


if __name__ == "__main__":
    main()
