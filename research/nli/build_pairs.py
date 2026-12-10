"""Build the premise/hypothesis pair files of the NLI experiment (research/nli/PREREG.md). No model is loaded here.

    python research/nli/build_pairs.py --contractnli <folder holding train.json, dev.json, test.json>

Writes research/nli/pairs/<set>.jsonl, one pair per line, and prints each file's SHA-256:

- dev1.jsonl, final1.jsonl: ContractNLI (CC BY 4.0, Koreeda and Manning 2021). Not committed; re-derived from the
  release by this script.
- dev2.jsonl: the guard corpus run through the app with the scripted model of scripts/score_guards.py.
- final2.jsonl: break-record rows of the unseen set (labels made before any NLI existed).
- final3.jsonl: Recording 6c replayed through the code in force.

For the app-derived sets the premise and hypothesis are captured where a run builds them: the enclosing sentences of
each verified quote (the `passages` handed to `decide`) and the conclusion after `label_handles` (stored on the finding).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKEND = REPO / "backend"
OUT = HERE / "pairs"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

DEV1_SEED = 2026
DEV1_MAX = {"Contradiction": 500, "Entailment": 1000}
EXCLUDED_FAMILIES = {"injection"}


def write(name: str, rows: list[dict[str, Any]]) -> str:
    OUT.mkdir(exist_ok=True)
    data = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    path = OUT / f"{name}.jsonl"
    path.write_bytes(data.encode("utf-8"))
    digest = hashlib.sha256(data.encode("utf-8")).hexdigest()
    print(f"{name}: {len(rows)} pairs, sha256 {digest}")
    return digest


# --- ContractNLI ---------------------------------------------------------------------------------------------------


def contractnli_pairs(folder: Path, split: str) -> tuple[list[dict[str, Any]], int]:
    """Entailment and Contradiction pairs of one split: premise = the annotated evidence spans in document order.
    Returns the pairs and the number skipped because their annotation holds no span."""
    data = json.loads((folder / f"{split}.json").read_text(encoding="utf-8"))
    hypotheses = {key: value["hypothesis"] for key, value in data["labels"].items()}
    rows: list[dict[str, Any]] = []
    skipped = 0
    for document in data["documents"]:
        text, spans = document["text"], document["spans"]
        for key, annotation in sorted(document["annotation_sets"][0]["annotations"].items()):
            if annotation["choice"] not in ("Entailment", "Contradiction"):
                continue
            indices = sorted(annotation["spans"])
            if not indices:
                skipped += 1
                continue
            quotes = [text[spans[i][0] : spans[i][1]].strip() for i in indices]
            rows.append(
                {
                    "id": f"{split}:{document['id']}:{key}",
                    "premise": " ".join(quotes),
                    "quotes": quotes,
                    "hypothesis": hypotheses[key],
                    "label": annotation["choice"],
                }
            )
    return rows, skipped


def dev1(folder: Path) -> list[dict[str, Any]]:
    pool: list[dict[str, Any]] = []
    for split in ("train", "dev"):
        rows, skipped = contractnli_pairs(folder, split)
        print(f"  contractnli {split}: {len(rows)} pairs, {skipped} skipped (no evidence span)")
        pool += rows
    pool.sort(key=lambda row: row["id"])
    chosen: list[dict[str, Any]] = []
    for label, limit in DEV1_MAX.items():
        of_label = [row for row in pool if row["label"] == label]
        chosen += of_label if len(of_label) <= limit else random.Random(DEV1_SEED).sample(of_label, limit)
    return sorted(chosen, key=lambda row: row["id"])


# --- capture from the app ------------------------------------------------------------------------------------------


@contextmanager
def capturing() -> Iterator[list[list[str]]]:
    """Record the passages each finding of a run hands to `decide`, in finding order."""
    from app.runs import service

    seen: list[list[str]] = []
    original = service.decide

    def recording(*args: Any, **kwargs: Any) -> Any:
        seen.append(list(kwargs.get("passages") or []))
        return original(*args, **kwargs)

    service.decide = recording  # type: ignore[assignment]
    try:
        yield seen
    finally:
        service.decide = original  # type: ignore[assignment]


def findings_of(session: Any, run_id: str) -> list[Any]:
    from app.models import Run

    run = session.get(Run, run_id)
    return sorted(run.findings, key=lambda finding: finding.ordinal)


def dev2() -> list[dict[str, Any]]:
    import score_guards
    from app.api import access
    from app.db import SessionLocal

    corpus = json.loads(score_guards.CORPUS.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    with score_guards.standalone_client() as client:
        provider = score_guards.Scripted()
        client.app.state.provider = provider  # type: ignore[attr-defined]
        for case in corpus["cases"]:
            if case["family"] in EXCLUDED_FAMILIES:
                continue
            access.run_starts.reset()
            provider.case = case
            text = score_guards.contract_text(corpus["contracts"][case["contract"]], case["id"])
            with capturing() as seen:
                document = client.post("/api/documents", files={"file": (f"{case['contract']}.txt", text.encode("utf-8"), "text/plain")})
                document.raise_for_status()
                started = client.post("/api/runs", json={"documentId": document.json()["id"], "guidanceId": None, "question": score_guards.question(case)})
                started.raise_for_status()
            with SessionLocal() as session:
                findings = findings_of(session, started.json()["id"])
            if len(findings) != 1 or len(seen) != 1:
                print(f"  skipped {case['id']}: {len(findings)} findings, {len(seen)} decide calls")
                continue
            (finding,) = findings
            rows.append(
                {
                    "id": case["id"],
                    "family": case["family"],
                    "part": case.get("part", "A"),
                    "expect": case["expect"],
                    "v23_status": finding.status,
                    "premise": " ".join(seen[0]),
                    "hypothesis": finding.conclusion,
                }
            )
    return rows


def final3(check_figure: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import score_guards
    from app.application.save_guidance import save_guidance
    from app.application.start_run import start_run
    from app.db import SessionLocal
    from app.goldens.replay import RECORDINGS_DIR, RecordedAnswers, load_recording, outcome_counts
    from app.goldens.service import ensure_golden_document, judge, load_set
    from app.analysis.service import load_prompt
    from app.models import Run
    from app.runs.service import execute_run

    recording = load_recording(RECORDINGS_DIR / "6c.json")
    golden_set = load_set()
    rows: list[dict[str, Any]] = []
    verdicts = {}
    with score_guards.standalone_client(), SessionLocal() as session:
        prompt = load_prompt(recording.prompt_version)
        assert prompt.sha256 == recording.prompt_hash
        document = ensure_golden_document(session, golden_set)
        provider = RecordedAnswers(recording.model, {a.question: a.raw_output for a in recording.answers.values()})
        for golden in golden_set.goldens:
            if golden.id not in recording.answers:
                continue
            guidance_id = save_guidance(session, golden.guidance, source="golden").guidance.id if golden.guidance else None
            with capturing() as seen:
                started = start_run(session, document.id, guidance_id, golden.question, provider, prompt_version=prompt.version, model=recording.model)
                if started.created:
                    execute_run(session, started.run.id, provider)
            session.expire_all()
            verdict = judge(golden, session.get(Run, started.run.id))
            verdicts[golden.id] = verdict
            findings = findings_of(session, started.run.id)
            if started.created and len(seen) != len(findings):
                raise SystemExit(f"{golden.id}: {len(seen)} decide calls for {len(findings)} findings")
            for finding, passages in zip(findings, seen, strict=False):
                rows.append(
                    {
                        "id": f"{golden.id}:{finding.ordinal}",
                        "golden": golden.id,
                        "golden_outcome": verdict.outcome,
                        "v23_status": finding.status,
                        "premise": " ".join(passages),
                        "hypothesis": finding.conclusion,
                    }
                )
    counts = outcome_counts(verdicts)
    if check_figure and counts != recording.replayed:
        raise SystemExit(f"the replay gives {counts}, the recording states {recording.replayed}")
    return rows, counts


def final2() -> list[dict[str, Any]]:
    record = json.loads((REPO / "src" / "components" / "break" / "break-record.json").read_text(encoding="utf-8"))
    unseen = [row for row in record["rejectedFix"]["rows"] if row["set"] == "unseen"]
    labels = [row["label"] for row in unseen]
    if (labels.count("correct"), labels.count("wrong_party"), len(labels)) != (32, 8, 40):
        raise SystemExit(f"break-record unseen rows are not 32 correct + 8 wrong_party: {labels}")
    # The record keeps the question, conclusion and quotes of the 8 wrong_party rows only; the 32 correct rows carry
    # labels and party names but no text (PREREG.md, amendment 1), so only the 8 can be scored.
    rows = [row for row in unseen if "quotes" in row and "conclusion" in row]
    if [row["label"] for row in rows] != ["wrong_party"] * 8:
        raise SystemExit("expected the text of exactly the 8 wrong_party rows")
    return [
        {
            "id": f"{row['session']}:{row['case']}:{row['finding']}",
            "label": row["label"],
            "premise": " ".join(row["quotes"]),
            "quotes": row["quotes"],
            "hypothesis": row["conclusion"],
        }
        for row in rows
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--contractnli", type=Path, required=True)
    args = parser.parse_args()
    hashes = {"dev1": write("dev1", dev1(args.contractnli))}
    test, skipped = contractnli_pairs(args.contractnli, "test")
    print(f"  contractnli test: {skipped} skipped (no evidence span); contradiction pairs: {sum(r['label'] == 'Contradiction' for r in test)}")
    hashes["final1"] = write("final1", test)
    hashes["final2"] = write("final2", final2())
    hashes["dev2"] = write("dev2", dev2())
    rows, counts = final3()
    print(f"  replay of 6c: {counts['passes']} of {counts['of']}, as the recording states")
    hashes["final3"] = write("final3", rows)
    (OUT / "hashes.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
