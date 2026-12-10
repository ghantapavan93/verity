"""Score the NLI experiment's pairs (research/nli/PREREG.md). CPU only, deterministic.

    python research/nli/score_nli.py canary --models <dir>
    python research/nli/score_nli.py dev    --models <dir>      # every model on DEV-1 and DEV-2, writes frozen.json
    python research/nli/score_nli.py final  --models <dir>      # refuses unless sha256(frozen.json) is in PREREG.md

<dir> holds one folder per model (small, base, large), each a snapshot of the pinned Hub revision in MODELS.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

HERE = Path(__file__).resolve().parent
PAIRS = HERE / "pairs"
RESULTS = HERE / "results"
FROZEN = HERE / "frozen.json"
PREREG = HERE / "PREREG.md"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "backend"))

MODELS = {
    "small": ("cross-encoder/nli-deberta-v3-small", "fa2804872c3b4bd748f38c0185cc85775361e735"),
    "base": ("MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli", "6f5cf0a2b59cabb106aca4c287eed12e357e90eb"),
    "large": ("MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli", "b3546ea6b0346eb6f8d5d68b13c7dc6d0376b3d7"),
}
SIZE_ORDER = ["small", "base", "large"]
TAUS = [0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.93, 0.95, 0.97, 0.99]
MAX_LENGTH = 512
THREADS = 4
BATCH = 16
DEV1_FALSE_LOWER_MAX = 0.02
LATENCY_PAIRS = 200  # the first 200 FINAL-1 pairs by id, batch size 1, after 10 warm-up pairs


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pairs(name: str) -> list[dict[str, Any]]:
    path = PAIRS / f"{name}.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return rows


def frozen_hash_in_prereg(name: str) -> None:
    expected = json.loads((PAIRS / "hashes.json").read_text(encoding="utf-8"))[name]
    actual = hashlib.sha256((PAIRS / f"{name}.jsonl").read_bytes()).hexdigest()
    if actual != expected or expected not in PREREG.read_text(encoding="utf-8"):
        raise SystemExit(f"{name}.jsonl does not match the hash frozen in PREREG.md")


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def binomial_upper_tail(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p), exact."""
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k, n + 1))


class Scorer:
    def __init__(self, folder: Path, name: str) -> None:
        torch.set_num_threads(THREADS)
        torch.use_deterministic_algorithms(True)
        self.name = name
        self.hub_id, self.revision = MODELS[name]
        self.tokenizer = AutoTokenizer.from_pretrained(folder, local_files_only=True)
        self.model = AutoModelForSequenceClassification.from_pretrained(folder, local_files_only=True, use_safetensors=True)
        self.model.eval()
        labels = {int(i): str(label).lower() for i, label in self.model.config.id2label.items()}
        self.label_map = labels
        self.contradiction = next(i for i, label in labels.items() if label.startswith("contradiction"))
        self.entailment = next(i for i, label in labels.items() if label.startswith("entailment"))

    def too_long(self, premise: str, hypothesis: str) -> bool:
        return len(self.tokenizer(premise, hypothesis, truncation=False)["input_ids"]) > MAX_LENGTH

    @torch.inference_mode()
    def probabilities(self, pairs: Sequence[tuple[str, str]]) -> list[tuple[float, float]]:
        encoded = self.tokenizer(
            [p for p, _ in pairs], [h for _, h in pairs], truncation="only_first", max_length=MAX_LENGTH, padding=True, return_tensors="pt"
        )
        probs = torch.softmax(self.model(**encoded).logits.float(), dim=-1)
        return [(float(row[self.contradiction]), float(row[self.entailment])) for row in probs]

    def score(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """P(contradiction) and P(entailment) per row; rows whose pair exceeds MAX_LENGTH are marked truncated."""
        order = sorted(range(len(rows)), key=lambda i: len(rows[i]["premise"]) + len(rows[i]["hypothesis"]))
        out: dict[int, dict[str, Any]] = {}
        for start in range(0, len(order), BATCH):
            chunk = order[start : start + BATCH]
            probs = self.probabilities([(rows[i]["premise"], rows[i]["hypothesis"]) for i in chunk])
            for i, (p_c, p_e) in zip(chunk, probs, strict=True):
                out[i] = {
                    "id": rows[i]["id"],
                    "p_contradiction": round(p_c, 6),
                    "p_entailment": round(p_e, 6),
                    "truncated": self.too_long(rows[i]["premise"], rows[i]["hypothesis"]),
                }
        return [out[i] for i in range(len(rows))]

    def latency_ms(self, rows: list[dict[str, Any]]) -> list[float]:
        for row in rows[:10]:
            self.probabilities([(row["premise"], row["hypothesis"])])
        times = []
        for row in rows:
            started = time.perf_counter()
            self.probabilities([(row["premise"], row["hypothesis"])])
            times.append((time.perf_counter() - started) * 1000)
        return times


def lowered(score: dict[str, Any], tau: float) -> bool:
    return not score["truncated"] and score["p_contradiction"] >= tau


def save(name: str, rows: list[dict[str, Any]]) -> None:
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{name}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


# --- canary -------------------------------------------------------------------------------------------------------


def canary(models: Path) -> dict[str, Any]:
    dev1 = sorted(load_pairs("dev1"), key=lambda r: r["id"])[:20]
    report: dict[str, Any] = {}
    for name in SIZE_ORDER:
        scorer = Scorer(models / name, name)
        flip = scorer.probabilities([("The Supplier shall pay the fee.", "The Supplier shall not pay the fee.")])[0]
        same = scorer.probabilities([("The Supplier shall pay the fee.", "The Supplier shall pay the fee.")])[0]
        party = scorer.probabilities([("Supplier shall indemnify Buyer.", "Buyer indemnifies Supplier.")])[0]
        first = scorer.score(dev1)
        second = scorer.score(dev1)
        deterministic = all(
            abs(a["p_contradiction"] - b["p_contradiction"]) <= 1e-6 and abs(a["p_entailment"] - b["p_entailment"]) <= 1e-6
            for a, b in zip(first, second, strict=True)
        )
        ok = flip[0] >= 0.5 and flip[0] == max(flip[0], flip[1], 1 - flip[0] - flip[1]) and same[1] >= 0.5 and deterministic
        report[name] = {
            "hub_id": scorer.hub_id,
            "revision": scorer.revision,
            "label_map": scorer.label_map,
            "negation_pair": {"p_contradiction": round(flip[0], 4), "p_entailment": round(flip[1], 4)},
            "identity_pair": {"p_contradiction": round(same[0], 4), "p_entailment": round(same[1], 4)},
            "party_swap_pair_recorded_no_gate": {"p_contradiction": round(party[0], 4), "p_entailment": round(party[1], 4)},
            "deterministic_on_20_dev1_pairs": deterministic,
            "passed": ok,
        }
        print(name, json.dumps(report[name]))
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "canary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


# --- dev ----------------------------------------------------------------------------------------------------------


def dev(models: Path) -> None:
    canary_report = json.loads((RESULTS / "canary.json").read_text(encoding="utf-8"))
    dev1, dev2 = load_pairs("dev1"), load_pairs("dev2")
    for name in ("dev1", "dev2"):
        frozen_hash_in_prereg(name)
    table: list[dict[str, Any]] = []
    choices: dict[str, dict[str, Any]] = {}
    for name in SIZE_ORDER:
        if not canary_report[name]["passed"]:
            print(f"{name}: canary failed, excluded")
            continue
        scorer = Scorer(models / name, name)
        started = time.perf_counter()
        s1, s2 = scorer.score(dev1), scorer.score(dev2)
        print(f"{name}: scored DEV-1 and DEV-2 in {time.perf_counter() - started:.0f} s")
        save(f"dev1-{name}", s1)
        save(f"dev2-{name}", s2)
        contradictions = [s for s, r in zip(s1, dev1, strict=True) if r["label"] == "Contradiction"]
        entailments = [s for s, r in zip(s1, dev1, strict=True) if r["label"] == "Entailment"]
        kept_right = [s for s, r in zip(s2, dev2, strict=True) if r["expect"] == "pass" and r["v23_status"] == "pass"]
        missed = [s for s, r in zip(s2, dev2, strict=True) if r["expect"] == "lower" and r["v23_status"] == "pass"]
        for tau in TAUS:
            row = {
                "model": name,
                "tau": tau,
                "dev1_catch": sum(lowered(s, tau) for s in contradictions),
                "dev1_contradictions": len(contradictions),
                "dev1_false_lower": sum(lowered(s, tau) for s in entailments),
                "dev1_entailments": len(entailments),
                "dev1_truncated": sum(s["truncated"] for s in s1),
                "dev2_new_wrong": sum(lowered(s, tau) for s in kept_right),
                "dev2_new_catches_of_v23_misses": sum(lowered(s, tau) for s in missed),
                "dev2_v23_misses": len(missed),
            }
            row["feasible"] = row["dev1_false_lower"] / row["dev1_entailments"] <= DEV1_FALSE_LOWER_MAX and row["dev2_new_wrong"] == 0
            table.append(row)
            if row["feasible"] and name not in choices:
                choices[name] = row
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "dev-table.json").write_text(json.dumps(table, indent=2) + "\n", encoding="utf-8")
    for row in table:
        print(
            f"{row['model']:5} tau {row['tau']:.2f}: catch {row['dev1_catch']}/{row['dev1_contradictions']}, false lower "
            f"{row['dev1_false_lower']}/{row['dev1_entailments']}, DEV-2 new wrong {row['dev2_new_wrong']}, "
            f"v23 misses caught {row['dev2_new_catches_of_v23_misses']}/{row['dev2_v23_misses']}{'  feasible' if row['feasible'] else ''}"
        )
    if not choices:
        (RESULTS / "dev-decision.json").write_text(json.dumps({"decision": "rejected at dev"}, indent=2) + "\n", encoding="utf-8")
        print("no model and tau is feasible: rejected at dev")
        return
    best = max(choices.values(), key=lambda r: r["dev1_catch"] / r["dev1_contradictions"])
    tied = [r for r in choices.values() if best["dev1_catch"] / best["dev1_contradictions"] - r["dev1_catch"] / r["dev1_contradictions"] <= 0.02]
    pick = min(tied, key=lambda r: SIZE_ORDER.index(r["model"]))
    hub_id, revision = MODELS[pick["model"]]
    frozen = {
        "model": pick["model"],
        "hub_id": hub_id,
        "revision": revision,
        "label_map": canary_report[pick["model"]]["label_map"],
        "tau_c": pick["tau"],
        "max_length": MAX_LENGTH,
        "truncation": "only_first; a pair longer than max_length gets no decision",
        "threads": THREADS,
        "batch": BATCH,
        "premise_rule": "enclosing sentences of the verified quotes, joined in order (ContractNLI: evidence spans in document order)",
        "per_model_lowest_feasible_tau": {name: row["tau"] for name, row in choices.items()},
    }
    FROZEN.write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf-8")
    print(f"frozen: {pick['model']} at tau {pick['tau']}; sha256 {sha256_file(FROZEN)}")


# --- final --------------------------------------------------------------------------------------------------------


def v23_text_checks(quotes: list[str], conclusion: str) -> bool:
    """Policy-v23's context-free text checks on a pass: True when either lowers it."""
    from app.runs.status import Decision, check_polarity, check_substance, lower

    decision = Decision("pass", "model_hint")
    decision = lower(decision, check_polarity, quotes, conclusion)
    decision = lower(decision, check_substance, quotes, conclusion)
    return decision.status != "pass"


@contextmanager
def nli_in_the_run(scores: dict[tuple[str, str], float], tau: float) -> Iterator[list[dict[str, Any]]]:
    """Apply the check inside a replay, offline: after check_substance, a pass whose (premise, hypothesis) scored
    P(contradiction) >= tau becomes needs_review. The scores were computed beforehand from final3.jsonl."""
    from app.runs import service
    from app.runs.status import Decision

    applied: list[dict[str, Any]] = []
    passages: list[list[str]] = []
    original_decide, original_substance = service.decide, service.check_substance

    def decide(*args: Any, **kwargs: Any) -> Any:
        passages.append(list(kwargs.get("passages") or []))
        return original_decide(*args, **kwargs)

    def substance(decision: Any, quotes: Any, conclusion: Any) -> Any:
        after = original_substance(decision, quotes, conclusion)
        premise = " ".join(passages[-1]) if passages else ""
        p = scores.get((premise, conclusion or ""))
        if after.status == "pass" and p is not None and p >= tau:
            applied.append({"premise": premise, "hypothesis": conclusion, "p_contradiction": p})
            return Decision("needs_review", "position_check", f"an NLI model read the answer as contradicted by its quotes (p={p:.2f})")
        return after

    service.decide, service.check_substance = decide, substance  # type: ignore[assignment]
    try:
        yield applied
    finally:
        service.decide, service.check_substance = original_decide, original_substance  # type: ignore[assignment]


def replay_with(scores: dict[tuple[str, str], float], tau: float) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    import build_pairs

    with nli_in_the_run(scores, tau) as applied:
        _, counts = build_pairs.final3(check_figure=False)
    return counts, applied


def final(models: Path) -> None:
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    digest = sha256_file(FROZEN)
    if digest not in PREREG.read_text(encoding="utf-8"):
        raise SystemExit(f"sha256(frozen.json) = {digest} is not recorded in PREREG.md: commit it there first")
    if (RESULTS / "final-summary.json").exists():
        raise SystemExit("FINAL sets were scored already; a FINAL set is scored once (PREREG.md)")
    for name in ("final1", "final2", "final3"):
        frozen_hash_in_prereg(name)
    f1, f2, f3 = load_pairs("final1"), load_pairs("final2"), load_pairs("final3")
    tau = frozen["tau_c"]
    summary: dict[str, Any] = {"frozen": frozen, "frozen_sha256": digest, "models": {}}
    for name in [frozen["model"]] + [m for m in SIZE_ORDER if m != frozen["model"]]:
        role = "primary" if name == frozen["model"] else "secondary"
        scorer = Scorer(models / name, name)
        s1, s2, s3 = scorer.score(f1), scorer.score(f2), scorer.score(f3)
        save(f"final1-{name}", s1)
        save(f"final2-{name}", s2)
        save(f"final3-{name}", s3)
        c = [s for s, r in zip(s1, f1, strict=True) if r["label"] == "Contradiction"]
        e = [s for s, r in zip(s1, f1, strict=True) if r["label"] == "Entailment"]
        catch, false_lower = sum(lowered(s, tau) for s in c), sum(lowered(s, tau) for s in e)
        rate = sum(lowered(s, tau) for s in s1) / len(s1)
        result: dict[str, Any] = {
            "role": role,
            "final1": {
                "contradictions": len(c),
                "caught": catch,
                "catch_rate": catch / len(c),
                "catch_wilson95": wilson(catch, len(c)),
                "entailments": len(e),
                "false_lowered": false_lower,
                "false_lower_rate": false_lower / len(e),
                "false_lower_wilson95": wilson(false_lower, len(e)),
                "overall_lowering_rate": rate,
                "p_catch_above_matched_random": binomial_upper_tail(catch, len(c), rate),
                "truncated": sum(s["truncated"] for s in s1),
                "truncated_rate": sum(s["truncated"] for s in s1) / len(s1),
            },
            "final2": {
                "rows": len(f2),
                "wrong_party_caught": sum(lowered(s, tau) for s in s2),
                "truncated": sum(s["truncated"] for s in s2),
                "lowered_ids": [s["id"] for s in s2 if lowered(s, tau)],
            },
        }
        must = [(s, r) for s, r in zip(s3, f3, strict=True) if r["golden_outcome"] == "pass" and r["v23_status"] == "pass"]
        failing = [(s, r) for s, r in zip(s3, f3, strict=True) if r["golden_outcome"] == "fail" and r["v23_status"] == "pass"]
        result["final3"] = {
            "must_not_lower": len(must),
            "must_not_lower_lowered": [{"id": r["id"], "p": s["p_contradiction"], "hypothesis": r["hypothesis"]} for s, r in must if lowered(s, tau)],
            "lowered_in_failing_goldens": [{"id": r["id"], "p": s["p_contradiction"], "hypothesis": r["hypothesis"]} for s, r in failing if lowered(s, tau)],
            "truncated": sum(s["truncated"] for s in s3),
            "truncated_rate": sum(s["truncated"] for s in s3) / len(s3),
        }
        if role == "primary":
            by_pair = {(r["premise"], r["hypothesis"]): s["p_contradiction"] for s, r in zip(s3, f3, strict=True) if not s["truncated"]}
            counts, applied = replay_with(by_pair, tau)
            result["final3"]["replay_with_check"] = counts
            result["final3"]["replay_lowered"] = len(applied)
            first = sorted(f1, key=lambda r: r["id"])[:LATENCY_PAIRS]
            times = scorer.latency_ms(first)
            result["latency_ms"] = {"pairs": len(times), "p50": statistics.median(times), "p95": sorted(times)[math.ceil(0.95 * len(times)) - 1]}
        summary["models"][name] = result
        print(name, role, json.dumps({k: v for k, v in result.items() if k != "final3"}, default=str)[:900])
    summary["baseline_policy_v23"] = {
        "final1_caught": sum(v23_text_checks(r["quotes"], r["hypothesis"]) for r in f1 if r["label"] == "Contradiction"),
        "final1_false_lowered": sum(v23_text_checks(r["quotes"], r["hypothesis"]) for r in f1 if r["label"] == "Entailment"),
        "final2_wrong_party_caught": sum(v23_text_checks(r["quotes"], r["hypothesis"]) for r in f2),
    }
    (RESULTS / "final-summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
    print("baseline policy-v23 text checks:", summary["baseline_policy_v23"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("step", choices=["canary", "dev", "final"])
    parser.add_argument("--models", type=Path, required=True)
    args = parser.parse_args()
    {"canary": canary, "dev": dev, "final": final}[args.step](args.models)


if __name__ == "__main__":
    main()
