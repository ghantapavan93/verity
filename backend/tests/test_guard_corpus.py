"""The held-out guard corpus (tests/fixtures/guard_corpus.json, docs/GUARD-CORPUS.md) as a gate on regression, not on a
score: every case the committed baseline scored right must still be scored right. A change that catches more updates
the baseline (`scripts/score_guards.py --write-baseline`) and the numbers README states, which this test also pins."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1]
BASELINE = BACKEND / "tests" / "fixtures" / "guard_corpus_baseline.json"
README = BACKEND.parent / "README.md"
LANDING = BACKEND.parent / "src" / "components" / "workbench" / "landing" / "LandingStory.tsx"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


score_guards = _load("score_guards", BACKEND / "scripts" / "score_guards.py")


def test_no_case_the_baseline_scored_right_is_now_scored_wrong(client: TestClient) -> None:
    corpus = json.loads(score_guards.CORPUS.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert set(baseline) == {case["id"] for case in corpus["cases"]}, "a case was added or removed: write the baseline again"
    results = score_guards.score(client, corpus)
    worse = score_guards.regressions(results, baseline)
    assert not worse, [(r.id, r.status, r.reason[:120]) for r in worse]


def _counts(part: str | None) -> tuple[int, int, int, int]:
    """(caught, should be lowered, lowered falsely, should pass) under the baseline, for one part or (None) all."""
    corpus = json.loads(score_guards.CORPUS.read_text(encoding="utf-8"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    cases = [case for case in corpus["cases"] if part is None or case.get("part", "A") == part]
    lower = [case for case in cases if case["expect"] == "lower"]
    keep = [case for case in cases if case["expect"] == "pass"]
    caught = sum(baseline[case["id"]] for case in lower)
    lowered = sum(not baseline[case["id"]] for case in keep)
    return caught, len(lower), lowered, len(keep)


def test_readme_states_the_baseline_numbers() -> None:
    """README's "Verified results" give the baseline's catch and false-lower counts, per part and in all."""
    readme = " ".join(README.read_text(encoding="utf-8").split())
    for part in ("A", "B", None):
        caught, lower, lowered, keep = _counts(part)
        stated = f"caught {caught} of {lower}, lowered {lowered} of {keep}"
        assert stated in readme, f"README does not state part {part or 'all'}: {stated}"
    assert "written by the code's author" in readme


# Part B, the held-out cases, as policy-v23 first scored them: written after its code and before it ran on them. Fixes
# made since saw these results, so a later score on part B is not a held-out number; README and the first screen lead
# with this one.
FIRST_SCORED_PART_B = (23, 26, 1, 27)


def test_the_held_out_numbers_stated_are_the_first_score_and_the_code_does_no_worse() -> None:
    caught, lower, lowered, keep = _counts("B")
    first_caught, first_lower, first_lowered, first_keep = FIRST_SCORED_PART_B
    assert (lower, keep) == (first_lower, first_keep)
    assert caught >= first_caught and lowered <= first_lowered
    stated = f"caught {first_caught} of {first_lower}, lowered {first_lowered} of {first_keep}"
    assert stated in " ".join(README.read_text(encoding="utf-8").split())


def test_the_first_screen_states_the_held_out_numbers() -> None:
    """The landing page's line on what code lowers cites the held-out cases as first scored, and says who wrote them."""
    story = " ".join(LANDING.read_text(encoding="utf-8").split())
    caught, lower, lowered, keep = FIRST_SCORED_PART_B
    assert f"caught {caught} of the {lower} that should be lowered" in story
    assert f"lowered {lowered} of the {keep} that should pass" in story
    assert "its author wrote" in story
