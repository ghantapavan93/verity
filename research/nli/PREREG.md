# Pre-registration: an NLI contradiction check (lower-only), evaluated offline

Written 2026-12-10, before any NLI model or ContractNLI file was downloaded to this machine, and committed and pushed
before the pair files were built. Each later step is its own commit, pushed before the next, so the order can be
checked against the repository's history. Everything in this folder is research: no app code, CI job, lockfile,
Dockerfile or demo changes in this phase.

## Question

Policy-v23's checks are word lists. `check_polarity` sees a negation only when one is written
(`backend/app/runs/status.py:1246-1248`, `docs/LIMITATIONS.md`): an answer that inverts a clause without a negation word,
or reverses who holds a right, passes. Can an off-the-shelf Hugging Face NLI cross-encoder catch answers contradicted by
their own verified quotes that the word lists miss, without lowering right answers?

The hypothesis is not that a model reading beats code. It is that a contradiction classifier, used only to lower, may
catch some inversions the lexical checks cannot see. A negative result is reported as such and nothing is wired.

## The check under test

Lower a `pass` to `needs_review` if and only if P(contradiction | premise, hypothesis) >= tau_c.

- Premise: the enclosing sentences of the finding's verified quotes, as the run builds them
  (`backend/app/runs/service.py`, `enclosing_sentences`), joined in order with a space.
- Hypothesis: the finding's conclusion after `label_handles`.
- A pair whose premise does not fit in `max_length` tokens gets **no decision**: it is never lowered, and is counted.
- It can only lower. It never raises a status, never touches a withheld finding, and is applied after every existing
  check, so it cannot turn an unsupported answer into a supported one.

## Models (fixed now; a rejected model is reported, never replaced)

| Name | Hub id | Stated licence (to confirm on the card) |
|---|---|---|
| M-small | `cross-encoder/nli-deberta-v3-small` | Apache-2.0 |
| M-base | `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` | MIT |
| M-large | `MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli` | to confirm |

Before a model is loaded its card is read. It is rejected if its training data lists ContractNLI or CUAD, if it needs
`trust_remote_code`, or if it ships no safetensors. Load: `AutoModelForSequenceClassification`, `use_safetensors=True`,
the revision SHA pinned after the first fetch, CPU, fp32, eval mode, `torch.set_num_threads(4)`,
`torch.use_deterministic_algorithms(True)`, `max_length=512`, premise truncated first. **Label indices are read from
`config.id2label`, never assumed**: checkpoints differ in label order, and an assumed order inverts the check silently.

## Data sets

| Set | Role | Pairs | Ground truth |
|---|---|---|---|
| DEV-1 | choose tau and model | ContractNLI train + dev, Entailment and Contradiction only. Premise: the annotated evidence spans joined in document order. Hypothesis: the ContractNLI hypothesis. Subsample, fixed now: all Contradiction pairs up to 500 and Entailment pairs up to 1,000, drawn with `random.Random(2026)` after sorting by (document id, hypothesis key) | ContractNLI expert annotators |
| DEV-2 | regression check (seen) | the guard corpus (`backend/tests/fixtures/guard_corpus.json`), injection family excluded, each case run through the app with the scripted model of `scripts/score_guards.py`; premise and hypothesis captured where the run builds them | case author; seen before |
| FINAL-1 | primary, independent | ContractNLI test split, Entailment and Contradiction only, premise and hypothesis as DEV-1, no subsampling | ContractNLI expert annotators |
| FINAL-2 | real model outputs, labels made before any NLI existed | `src/components/break/break-record.json` rows with `set == "unseen"`. The builder asserts 32 `correct` and 8 `wrong_party` and aborts otherwise. Premise: the recorded quotes joined (their enclosing sentences are not recorded: a stated limit). Hypothesis: the recorded conclusion | labels in `break-record.json` |
| FINAL-3 | false lowers on real answers | Recording 6c (`backend/app/goldens/recordings/6c.json`, 44 qwen3:8b answers) replayed through policy-v23 in a temporary store, every finding that is still `pass`; premise and hypothesis captured as DEV-2 | see the FINAL-3 rule below |

NotMentioned pairs are excluded from every primary endpoint.

**FINAL-3 rule (a deviation from the reviewer's protocol, fixed now).** The protocol asked for a blind human label of
each FINAL-3 finding before any download. This run is unattended and no human labeller is available, so no new labels
are made. Instead every FINAL-3 finding that is `pass` under policy-v23 in a golden the replay judges `pass` counts as
**must not be lowered**. This is stricter than "supported only": any lowering of one counts as a false lower. Lowerings
in goldens judged `fail` are listed with their text and counted in neither direction.

## Steps

1. This file, committed and pushed.
2. Pair builders (`research/nli/build_pairs.py`) run with no model on the machine. The SHA-256 of each pair file and
   the Contradiction count of FINAL-1 are written into this file, committed and pushed. Pair files from ContractNLI are
   not committed (CC BY 4.0 data, re-derived by the builder); the guard, break-record and replay pair files are.
3. Download the models, read the cards, run the canary.
4. Dev selection on DEV-1 and DEV-2 only. Write `frozen.json` (model id, revision SHA, label map, tau_c, max_length,
   threads, premise rule); commit its SHA-256 into this file; push.
5. Score each FINAL set once. The scorer refuses a FINAL set unless `sha256(frozen.json)` equals the value recorded here.
6. `docs/NLI.md` with every result, win or lose.

## Canary (before dev selection; abort if it fails)

- "The Supplier shall pay the fee." / "The Supplier shall not pay the fee." → argmax contradiction, P >= 0.5.
- "The Supplier shall pay the fee." / "The Supplier shall pay the fee." → argmax entailment, P >= 0.5.
- "Supplier shall indemnify Buyer." / "Buyer indemnifies Supplier." → recorded, no gate.
- The same 20 DEV-1 pairs scored twice give identical scores to 1e-6.

## Dev selection (frozen now)

For each model and each tau in {0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.93, 0.95, 0.97, 0.99}:

- Feasible: DEV-1 Entailment false-lower <= 2.0%, and no DEV-2 case that policy-v23 scores right becomes wrong.
- Take the lowest feasible tau per model, then the model with the highest DEV-1 Contradiction catch at its tau. Ties
  within 2 percentage points go to the smaller model.
- If nothing is feasible: stop, report "rejected at dev", score no FINAL set.

## Thresholds (primary model at the frozen tau; Wilson 95% intervals throughout)

**SUCCESS, all of:**

- FINAL-1: Contradiction catch >= 40%; Entailment false-lower <= 3% with Wilson upper bound <= 5%; the catch rate
  exceeds matched-rate random lowering (expected catch = the overall lowering rate on FINAL-1) with an exact one-sided
  binomial p < 0.05.
- FINAL-2: at most 1 of the 32 `correct` rows lowered. Catches of the 8 `wrong_party` rows are reported against
  policy-v23 on the same rows.
- FINAL-3: 0 must-not-lower findings lowered, and the replayed golden figure unchanged.
- Truncated pairs <= 5% in every FINAL set.
- Latency: p95 <= 500 ms per pair on this laptop's CPU, batch size 1, after 10 warm-up pairs.

**FAILURE, any of:** FINAL-1 false-lower > 5% or catch < 25%; FINAL-2 >= 3 of 32 correct rows lowered; FINAL-3 >= 2
must-not-lower findings lowered; truncation > 5% in a FINAL set; the canary fails.

**INCONCLUSIVE:** anything between. Not wired.

**Power rule:** if FINAL-1 holds fewer than 80 Contradiction pairs, the result can only be failure or inconclusive.

Significance alone never decides adoption; the effect sizes above do.

## Baselines (same pairs, same session)

- Policy-v23's text checks that need no contract context, `check_polarity` and `check_substance`, on FINAL-1 and
  FINAL-2 pairs (the cut and condition checks need the surrounding contract, which these sets do not carry: a stated
  limit). The full app on DEV-2 and FINAL-3.
- Always keep: 0% catch, 0% false lower.
- Matched-rate random lowering, computed exactly.

## Re-runs

Inference on CPU is deterministic. A crash restarts the whole set with the same `frozen.json`, and the restart is
logged. A FINAL set is scored once; changing the model, tau, premise rule, max_length or label map after the first
FINAL score burns the set. No re-run because of an outcome.

## Reported, win or lose (`docs/NLI.md`)

Every model and tau on dev; the frozen config and its hash; each FINAL set's n, catches, false lowers, Wilson
intervals, truncation, latency p50/p95; the two other models at the frozen tau, labelled secondary; download sizes and
licences; limits (general-domain NLI, not legal reading; FINAL-3 has no human labels; DEV-2 is author-written and seen;
FINAL-2's premise is the quotes alone; prompt injection is out of scope; what NLI says is a model's reading, not code's).

## If, and only if, every success threshold holds

Wire it off by default as a new status source with its own name (a checker model, never "code"), applied through
`lower()` after the existing checks, policy-v24 only when enabled, torch kept out of `requirements.lock`, and CI
replaying recorded scores keyed by `sha256(revision, premise, hypothesis)` so no model runs in CI. Wiring is judged by
zero changed outcomes when off and full parity with the offline decisions when on.
