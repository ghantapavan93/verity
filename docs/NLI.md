# An NLI contradiction check: a pre-registered test (result: inconclusive, not wired)

Policy-v23's polarity check works on words. It sees an inversion only when a negation is written, so an answer that
reverses a clause without one keeps its pass (`docs/LIMITATIONS.md`). This experiment asked whether an off-the-shelf
Hugging Face NLI cross-encoder, used only to lower a pass to needs review, catches answers their own quotes contradict
without lowering right ones.

The question, models, data, selection rule and thresholds were committed and pushed before any model or dataset was
downloaded: [`research/nli/PREREG.md`](../research/nli/PREREG.md). Each later step was pushed before the next began.
GitHub's push log (server time, UTC, 2026-12-10):

| Commit | Pushed | Step |
|---|---|---|
| f4be122 | 07:14:37 | pre-registration |
| cb6f80b | 07:17:19 | pair files and their hashes (Amendment 1) |
| 61789fd | 07:23:42 | scorer and canary |
| 71e4be4 | 07:40:49 | dev selection, `frozen.json` |
| f1b410c | 07:41:05 | the frozen config's hash re-recorded for the committed LF bytes (same content; the first value was the Windows CRLF working copy). PREREG.md holds both values, and the scorer's check is a substring match, so either would pass it |

The FINAL sets were then scored in one run, 07:41 to 07:57 UTC, with no restart (logs in `research/nli/results/`).

**Result: inconclusive.** On ContractNLI's expert-labelled NDA test pairs, the large model caught **122 of 220**
contradictions (55.5%) with **18 of 968** false lowers (1.9%). It missed two pre-registered thresholds: it lowered **1
of 40** passes in the golden replay, where the threshold was 0, and its p95 latency on this laptop's CPU was **991 ms**,
where the threshold was 500 ms. It lowered none of the 4 distinct recorded wrong-party answers. By the rule written
before the run, it is **not wired** into the app, and no dependency is added.

## Setup

| | |
|---|---|
| Check | lower `pass` to `needs_review` when P(contradiction) >= tau. Premise: the enclosing sentences of the finding's verified quotes. Hypothesis: the finding's conclusion. A pair over 512 tokens gets no decision |
| Models (pinned Hub revisions, safetensors, CPU, fp32) | `cross-encoder/nli-deberta-v3-small` (Apache-2.0, 568 MB) · `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` (MIT, 369 MB) · `MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli` (MIT, 870 MB). No model card lists ContractNLI or CUAD in training data; none needs `trust_remote_code` |
| Label order | read from each model's `config.id2label`. The small model orders (contradiction, entailment, neutral), the others (entailment, neutral, contradiction): an assumed order would have inverted the check |
| Canary | every model passed: "shall pay" against "shall not pay" read as contradiction, an identical pair as entailment, identical scores on a repeat run (`research/nli/results/canary.json`) |
| Inference | `torch.use_deterministic_algorithms(True)`, 4 threads, batch 16 for scoring, batch 1 for latency. fp32 CPU scores can differ in the last digits on other hardware; the committed scores are the reference |

| Set | Role | Pairs | Ground truth |
|---|---|---|---|
| DEV-1 | choose model and tau | 500 contradiction, 1,000 entailment from ContractNLI train + dev (seed 2026) | ContractNLI annotators |
| DEV-2 | no regression | 167 guard-corpus cases run through the app (injection family excluded) | case author; seen before |
| FINAL-1 | primary | ContractNLI test: all 220 contradiction and 968 entailment pairs (123 NDAs, 17 hypotheses) | ContractNLI annotators |
| FINAL-2 | secondary | the 8 unseen `wrong_party` rows of `/break` (4 distinct pairs, each recorded twice; the only rows of that set whose text is recorded). Premise: the quotes alone | AI-assisted labels made before this test |
| FINAL-3 | passes in the golden replay | Recording 6c (44 qwen3:8b answers) replayed: 40 findings that pass in a golden judged pass must not be lowered | the golden judge, no human label (see Deviations) |

## Dev selection

The rule: the lowest tau where DEV-1 false lowers stay at or under 2.0% and no DEV-2 case policy-v23 gets right turns
wrong; then the model with the highest DEV-1 catch.

| Model | Lowest feasible tau | DEV-1 catch | DEV-1 false lowers | DEV-2: v23 misses caught | DEV-2: new wrong |
|---|---|---|---|---|---|
| small | none (false lowers 2.4% even at 0.99) | — | — | 4 of 5 | 2 at every tau |
| base | 0.85 | 149 / 500 | 15 / 1,000 | 5 of 5 | 0 |
| **large** | **0.70** | **272 / 500** | **19 / 1,000** | **5 of 5** | **0** |

Frozen: large at tau 0.70 (`research/nli/frozen.json`). Every model and tau: `research/nli/results/dev-table.json`.
Two DEV-1 pairs were over 512 tokens and got no decision.

## Final results (each set scored once)

| Threshold (large, tau 0.70) | Required | Measured (Wilson 95%) | |
|---|---|---|---|
| FINAL-1 contradictions caught | >= 40% | **122 / 220 = 55.5%** (48.8–61.9%) | met |
| FINAL-1 entailments lowered | <= 3%, upper bound <= 5% | **18 / 968 = 1.9%** (1.2–2.9%) | met |
| Catch above random lowering at the same rate (11.8%) | p < 0.05 | exact binomial p < 1e-50 | met |
| FINAL-3 passes lowered | 0 of 40 | **1 of 40** (0.4–12.9%) | **missed** |
| FINAL-3 golden figure | unchanged | 37 of 44, same fails and same lowered goldens | met |
| Pairs truncated | <= 5% | 0 in every set | met |
| Latency, batch 1, 200 FINAL-1 pairs after 10 warm-up | p95 <= 500 ms | p50 534 ms, **p95 991 ms** | **missed** |

No failure threshold was hit, and not every success threshold was met: **inconclusive**, so not wired.

**FINAL-1 rests heavily on one hypothesis.** ContractNLI's test split has 17 hypothesis templates. One,
`nda-2` ("Confidential Information shall only include technical information"), holds 88 of the 220 contradictions
and 75 of the 122 catches. Without it the catch is **47 of 132 = 35.6%** (28.0–44.1%), below the 40% bar, with 13 of
962 false lowers (1.4%). Pairs from one template or one NDA are not independent, so the intervals and the binomial p
above overstate precision. Per template (contradictions caught / contradictions, entailments lowered / entailments):

| Template | Caught | False lowers | | Template | Caught | False lowers |
|---|---|---|---|---|---|---|
| nda-2 | 75 / 88 | 5 / 6 | | nda-4 | 2 / 7 | 0 / 103 |
| nda-1 | 10 / 36 | 0 / 24 | | nda-19 | 0 / 4 | 0 / 79 |
| nda-20 | 23 / 30 | 2 / 33 | | nda-3 | 2 / 3 | 1 / 73 |
| nda-17 | 5 / 25 | 0 / 24 | | nda-16, nda-5 | 0 / 2 | 1 / 130 |
| nda-7 | 5 / 25 | 4 / 77 | | 7 templates with no contradiction | — | 5 / 419 |

**The one pass lowered in FINAL-3** (`g05`, finding 1), P(contradiction) = 0.98:

> Quote's sentence: "The limitations and waivers contained in Sections 8.1 (Liability Caps) and 8.2 (Damages Waiver)
> apply to all liability, whether in tort (including negligence), contract, breach of statutory duty, or otherwise."
>
> Answer: "The exclusions in §8.2 apply to all liability, including tort, contract, breach of statutory duty, or
> otherwise. This is found in §8.3."

In the author's reading, made after seeing the result, the answer is supported apart from its citation sentence. Why
the model scored it a contradiction is a guess: "exclusions" against "limitations and waivers", or "found in §8.3"
against a quote that names 8.1 and 8.2.

**FINAL-2.** No model lowered any of the 4 distinct `wrong_party` answers (0 of 4, 0–49.0%), and neither do
policy-v23's text checks. In these 4 pairs the quote does not name the party the answer gives the right to, so in NLI
terms the pair is neutral by construction: the large model scored three of them below 0.01 for both contradiction and
entailment, and read the fourth (Q-3) as entailment (0.97). This is narrower than "NLI cannot catch a party swap": the
canary's synthetic swap, where both parties appear, was read as a contradiction by all three models. On DEV-2, which
the author wrote and had seen, the large model caught all 5 of v23's misses; on these 4 recorded answers it caught none.

**Secondary models at the same tau (0.70)**, for comparison only:

| Model | FINAL-1 caught | FINAL-1 false lowers | FINAL-3 passes lowered | Lowered in a failing golden |
|---|---|---|---|---|
| small | 111 / 220 (50.5%) | 54 / 968 (5.6%) | 0 of 40 | `g12:0` |
| base | 80 / 220 (36.4%) | 21 / 968 (2.2%) | 0 of 40 | `g12:0` |
| **large (primary)** | **122 / 220 (55.5%)** | **18 / 968 (1.9%)** | **1 of 40** | none |

**Policy-v23 on FINAL-1**, for context only: its context-free text checks (`check_polarity`, `check_substance`) lower
27 of 220 contradiction pairs and 85 of 968 entailment pairs. The comparison is uneven and supports no ranking: those
checks are built for a model's answer beside its own quote, and a ContractNLI hypothesis is a generic statement that
rarely shares its content words with the evidence, which is what `check_substance` lowers.

## Deviations from the protocol this test was derived from

- FINAL-3 has no blind human labels. The protocol asked for them before download; the pre-registration replaced them
  with a fixed rule (every pass in a golden the judge passes is must-not-lower), stricter than a labeller would be.
- FINAL-2's threshold on 32 correct rows was dropped, and its comparison with policy-v7's 0 of 8 with it (Amendment 1,
  pushed before the models were downloaded): the record keeps no text for the correct rows.
- The v23 baseline on FINAL-1 runs `check_polarity` and `check_substance`; the protocol named `check_cuts`, which needs
  the surrounding contract.
- The exploratory "unsupported" mode (low P(entailment)) was not run.
- The protocol's separate download-approval step was not taken: the data and models are free, permissively licensed,
  and need no account, and the downloads ran under the standing authorization for this work.

## What it shows and what it does not

- A pinned Hugging Face checkpoint can be loaded, its label order verified, and run deterministically on CPU. It can be
  measured on independent expert labels with the decision rule fixed in advance.
- On ContractNLI's NDA test pairs, with the annotators' evidence as the premise, the large model lowers 55% of
  contradictions and 1.9% of entailments, concentrated in one hypothesis.
- On this product's own answers it lowered 1 of 40 passes, caught none of 4 recorded wrong-party answers, and ran at
  about twice the latency budget on this laptop. Both missed thresholds were fixed before the run.
- Limits: general-domain NLI, not legal reading; a lowering it made would be a model's judgement, not a rule written
  in code. DEV-2 is author-written and was seen before. The `/break` labels are AI-assisted and only 4 distinct pairs
  have text. ContractNLI premises are annotated evidence spans, shorter than this app's enclosing sentences, so the
  latency here likely understates the app's. Prompt injection is out of scope.

What would change the verdict, none of it run here: a faster runtime for the large model (ONNX or int8 on CPU, or a
GPU), and a larger set of this product's own answers with human labels, to tell whether 1 in 40 is the true rate. Any
re-test needs a new pre-registration and new FINAL data. ContractNLI's test split is spent.

## Reproduce

Run from the repository root with the backend's dependencies plus `research/nli/requirements.txt`. Neither torch nor
transformers is added to `backend/requirements.lock`.

```
pip install -r research/nli/requirements.txt
python -c "from huggingface_hub import snapshot_download as d; [d(r, revision=v, local_dir=f'research/nli/models/{n}') for n, r, v in [('small', 'cross-encoder/nli-deberta-v3-small', 'fa2804872c3b4bd748f38c0185cc85775361e735'), ('base', 'MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli', '6f5cf0a2b59cabb106aca4c287eed12e357e90eb'), ('large', 'MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli', 'b3546ea6b0346eb6f8d5d68b13c7dc6d0376b3d7')]]"
python research/nli/build_pairs.py --contractnli <unzipped contract-nli/>   # rewrites the pair files; they must hash to PREREG.md's values
python research/nli/score_nli.py canary --models research/nli/models
python research/nli/score_nli.py dev    --models research/nli/models
python research/nli/score_nli.py final  --models research/nli/models
```

The scorer does not check which snapshot it loads: download the pinned revisions above. `final` refuses unless
sha256(frozen.json) is in PREREG.md, and refuses while `results/final-summary.json` exists, so delete the committed
results to re-run it. `build_pairs.py` overwrites the committed `dev2.jsonl`, `final3.jsonl` and `hashes.json`; a diff
afterwards shows any drift. Every score is committed under `research/nli/results/`.

ContractNLI: Koreeda and Manning, "ContractNLI: A Dataset for Document-level Natural Language Inference for Contracts",
Findings of EMNLP 2021. CC BY 4.0, https://stanfordnlp.github.io/contract-nli/. Its pairs are re-derived by
`build_pairs.py`, not redistributed here.
