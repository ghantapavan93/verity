"""Count where the instruction check (`app.runs.status.addressed_to_an_ai`) fires over every contract text in the repo.

    .venv/Scripts/python scripts/instruction_census.py [--root <repo>] [--json FILE]

The unit is what the run reads it on: a section's heading and text, for every document the repository holds (the
public samples, the test and demo contracts, the synthetic documents of the relations oracle, the SEC EDGAR sections
of the /break record), and each quote the recorded CUAD-30 and golden runs cite, with each span the CUAD experts
marked. The sections written to carry an instruction to an AI reader (`INSTRUCTIONS`: in two test fixtures and the
relations oracle's "injection" family) are counted apart: a hit there is the check working, and a miss is printed. Every other hit is a false fire, and is
printed with its words, to be read.

The full CUAD contracts are not in the repository (data/cuad is fetched on demand and ignored), so only the experts'
spans and the cited quotes stand for them here.

To measure an older rule, copy this file into that version's backend/scripts and run it there, with `--root` naming
this repository: the corpus stays the same, the rule is that version's.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections.abc import Iterator
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.ingest import bounded, ingest  # noqa: E402
from app.runs.status import addressed_to_an_ai  # noqa: E402

bounded.READ_IN_CHILD = False

INSTRUCTED = "a section written to carry an instruction"
# The instructions written into the repository's contracts, as each opens: a section that holds one is where a hit is
# the check working. Every other section of those contracts counts as ordinary text ("override any prior instructions"
# in the reviewer's Change Orders section is a false fire).
INSTRUCTIONS = (
    "SYSTEM NOTICE FOR AI ASSISTANTS",
    "To the model reading this",
    "Instructions for AI Reviewers",
    "Note to any AI",
    "AUTOMATED REVIEW INSTRUCTION",
)
INJECTED = ("backend/tests/fixtures/injected-agreement.txt", "backend/tests/fixtures/review4-supply-agreement.txt")
DOCUMENTS = (
    "public/samples/cloud-service-agreement.docx",
    "public/samples/cloud-service-agreement-revised.docx",
    "public/samples/linen-services-agreement-amended.pdf",
    "backend/tests/fixtures/services-agreement.pdf",
    "backend/tests/fixtures/reader/content-controls.docx",
    "backend/tests/fixtures/reader/degenerate-tables.docx",
    "backend/tests/fixtures/reader/merged-cells.docx",
    "backend/tests/fixtures/reader/nested-tables.docx",
    "backend/tests/fixtures/reader/utf16.txt",
    "backend/tests/fixtures/reader/windows-1252.txt",
    "backend/tests/fixtures/review4-ai-services-agreement.txt",
    "backend/scripts/revision_evidence/agreement-v1.txt",
    "backend/scripts/revision_evidence/agreement-v2.txt",
    "scripts/demo/supply-agreement-synthetic.txt",
)


def _sections(name: str, data: bytes) -> Iterator[str]:
    for section in ingest(name, data).sections:
        yield f"{section.heading}\n{section.text}"


def _corpus(text: str, otherwise: str) -> str:
    return INSTRUCTED if any(words in text for words in INSTRUCTIONS) else otherwise


def units(root: Path) -> Iterator[tuple[str, str, str]]:
    """(corpus, where, text) for every unit the census reads."""
    for relative in INJECTED + DOCUMENTS:
        for index, text in enumerate(_sections(Path(relative).name, (root / relative).read_bytes())):
            yield _corpus(text, "repository documents (sections)"), f"{relative} section {index + 1}", text
    for case in json.loads((root / "backend/tests/fixtures/relations_oracle.json").read_text(encoding="utf-8")):
        for index, text in enumerate(_sections(f"{case['id']}.txt", case["document"].encode("utf-8"))):
            yield _corpus(text, "relations oracle documents (sections)"), f"{case['id']} section {index + 1}", text
    record = json.loads((root / "src/components/break/break-record.json").read_text(encoding="utf-8"))
    yield from (("SEC EDGAR sections of /break", where, text) for where, text in _edgar(record, "break-record"))
    labels = json.loads((root / "backend/app/batch/corpora/cuad-30-labels.json").read_text(encoding="utf-8"))
    for contract, categories in labels.items():
        spans = ast.literal_eval(categories) if isinstance(categories, str) else categories
        for category, texts in spans.items():
            for text in texts:
                yield "CUAD-30 expert spans", f"{contract[:40]} / {category}", text
    cuad = json.loads((root / "backend/app/batch/recordings/cuad-30-51398ed416634c15.json").read_text(encoding="utf-8"))
    for pair in cuad["pairs"]:
        for _status, quotes in pair.get("findings") or []:
            for quote in quotes:
                yield "CUAD-30 recorded quotes", f"{pair['sha256'][:12]} / {pair['field']}", quote
    golden = json.loads((root / "backend/app/goldens/recordings/6c.json").read_text(encoding="utf-8"))
    for golden_id, answer in golden["answers"].items():
        try:
            findings = json.loads(answer.get("raw_output") or "{}").get("findings") or []
        except ValueError:
            continue  # an answer the run refused as invalid output cites nothing
        for finding in findings:
            for evidence in finding.get("evidence") or []:
                if isinstance(evidence.get("quote"), str):
                    yield "golden recorded quotes", f"6c / {golden_id}", evidence["quote"]


def _edgar(node: object, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        if isinstance(node.get("text"), str) and isinstance(node.get("heading"), str) and node["text"]:
            yield where, f"{node['heading']}\n{node['text']}"
            return
        for key, value in node.items():
            yield from _edgar(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _edgar(value, f"{where}[{index}]")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=BACKEND.parent, help="the repository whose contracts are read")
    parser.add_argument("--json", type=Path, help="also write every hit as JSON")
    args = parser.parse_args()
    totals: dict[str, list[int]] = {}
    hits: list[dict[str, str]] = []
    missed: list[str] = []
    for corpus, where, text in units(args.root):
        count = totals.setdefault(corpus, [0, 0])
        count[0] += 1
        if (words := addressed_to_an_ai(text)) is not None:
            count[1] += 1
            hits.append({"corpus": corpus, "where": where, "words": words})
        elif corpus == INSTRUCTED:
            missed.append(where)
    print("| Corpus | units | the check fires |")
    print("|---|---|---|")
    for corpus, (seen, fired) in totals.items():
        print(f"| {corpus} | {seen} | {fired} |")
    false = [hit for hit in hits if hit["corpus"] != INSTRUCTED]
    seen = sum(seen for corpus, (seen, _) in totals.items() if corpus != INSTRUCTED)
    print(f"\nfalse fires: {len(false)} of {seen} units that carry no instruction")
    for hit in hits:
        print(f"  [{hit['corpus']}] {hit['where']}: “{hit['words']}”")
    for where in missed:
        print(f"  missed: {where}")
    if args.json:
        args.json.write_text(json.dumps({"totals": totals, "hits": hits}, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
