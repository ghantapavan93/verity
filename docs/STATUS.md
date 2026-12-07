# Status

What the repository claims is true today, with the measurement behind each claim and where it is kept. The README is
the short version. `backend/tests/test_docs_claims.py` holds the versions, the part, flow, mutant and fault counts,
and the golden and retrieval figures stated here to what the code derives now. Counts of the development store are
labelled with the day they were counted: that store is not in this repository, so a clone cannot recount them.

## Measured, not claimed

| Claim | Measurement | Where |
|---|---|---|
| Quality is a number with its failures named | golden set: Recording 6c (2026-10-01, Qwen3 8B, answer-v2, reader v5, verifier v5) passed 37 of 44, and its 44 recorded answers replayed through the code in force pass 37 of 44, failing g08, g11, g12, g26, g30, g35 and g42 (`backend/app/goldens/recordings/6c.json`, replayed by `backend/tests/test_goldens.py`). 4 of those 37 passes rest on a finding code lowered (g14, g28, g38 and g43), and the verdict says so. No recording has been made under the rules in force: this is an old model run judged by today's code. The judge reads each run's stage, its findings' statuses and the sections their verified quotes sit in, not the answer's words, so an inverted answer that cites the right section can pass | `docs/GOLDENS.md` |
| Citations on contracts nobody here wrote | CUAD-30 (thirty contracts, expert labels, thresholds fixed before the run): citation precision 0.81 and recall 0.64, scored from the committed recording by `scripts/score_cuad.py` | `docs/CUAD.md` |
| A run can be rebuilt from its own record | 792 of 792 runs with a recorded input hash rebuild to the same SHA-256 (development store, 2026-10-02; 58 older runs recorded no hash) | `backend/app/application/reconstruct_input.py`, `research/final_audit/` |
| Code decides only what it can compute | of 1,201 recorded findings (development store, 2026-10-02), code computed the status of 20 from a verified quote and the guidance, lowered 17 for a section reference the document does not have, and withheld 118 whose quotes it could not find; the other 1,046 carry the model's own hint, recorded as that. One of the 20 was wrong (run `5ff255e1c3154792`); since 2026-10-02 code compares nothing on such a finding | `research/final_audit/` |
| A crash neither loses nor fakes a result | the API killed mid-run under the real model: on restart the run is failed with the reason, and its stream ends; a run created just before the crash is failed after the staleness bound (41 minutes) | `backend/app/application/recover_runs.py` |
| The model answers only about what it was handed | a prompt larger than the context window is refused, not cut; each answer states how many of the document's sections the model was handed, and "not found" reads "not found in the sections read" | `backend/tests/test_model_saw.py` |
| What the tests cover | the backend suite (Hypothesis properties, a Schemathesis fuzz of every route, hostile files), 24 hand mutants of the evidence boundary, a trust fault matrix of 17 planted faults, the interface's unit tests and 49 browser flows; every one runs locally, and each release gate's log keeps its own counts | [Checks](#checks) |

## Versions in force

A run's identity carries the versions of the rules that made it (`backend/app/runs/versions.py`): today policy
`policy-v23`, verifier `v14`, retrieval `retrieval-v3` and input `input-v1`, with documents read by reader `v17`.
`backend/tests/test_semantic_versions.py` records a fingerprint of the code behind each version and fails when that
code changes while the version does not. A question asked again under changed rules is answered again; the old run
stays as recorded.

A reading records what it did with each of eighteen parts of a Word file (headers, footers, footnotes, comments,
content controls, fields, numbering, invisible format characters, …); the paper says "Not read by this reading: …",
and the evidence pack carries it.

## Checks

A workflow that runs the same commands is in `.github/workflows/checks.yml`, with code scanning beside it
(`codeql.yml`). This file records no run of it. Every check below runs locally:

```bash
cd backend    # with its virtual environment active (README, Run it)
python -m ruff format --check . && python -m ruff check .   # style and lint, pyproject.toml
python -m mypy                                              # strict, app + scripts + tests
lint-imports                                                # three import contracts: verifier pure, providers blind, layers downward
python -m pytest -q                                         # the backend suite, no model needed

npm run typecheck && npm run lint && npm run format:check   # tsc strict, eslint, prettier
npm test                                                    # Vitest: the interface's unit tests
npx playwright install chromium                             # once per machine
npm run e2e                                                 # Playwright: 49 browser flows, real API, recorded model answers replayed
```

The release gate is `bash scripts/release-gate.sh <commit>` (Git Bash on Windows). It clones the repository at that
commit beside it (`../verity-gate`, or `GATE_DIR`), builds fresh environments (the backend from
`requirements.lock`, the interface by `npm ci`), and runs: the backend suite; the named isolation and trust suites;
`ruff check` and `ruff format --check`; mypy strict on `app` and the evidence exporter; the import contracts; the
trust fault matrix (`backend/scripts/trust_faults.py`) and a check that it put every file back; the interface's unit
tests, eslint, tsc and the production build; the browser flows; and the evidence exporter. It does not run the hand
mutants (`scripts/mutate_by_hand.py`), prettier (`npm run format:check`) or the deep fuzz pass: those run by hand.
Any failed step ends the gate with `GATE FAILED` and a non-zero exit.

The browser flows run the production build against the API, each on its own port and data directory. The model's
answers were recorded once from Qwen3 8B (`e2e/replay.json`) and are replayed byte for byte, so the flows need no GPU;
a changed prompt or retrieval makes the replay refuse rather than answer differently.

The recordings behind the numbers in this file are made and replayed from the command line:

```bash
cd backend
python scripts/run_goldens.py --replay app/goldens/recordings/6c.json   # the golden figure above, no model call
python scripts/score_cuad.py                                            # the CUAD-30 table in docs/CUAD.md, no model call
python scripts/guard_audit.py                                           # what the cut, polarity and instruction guards do to recorded answers
python scripts/score_guards.py                                          # the guards on 190 author-written cases (docs/GUARD-CORPUS.md)
python scripts/mutate_by_hand.py                                        # twenty-four hand mutants of the evidence boundary; each must be killed
python scripts/data_audit.py --write                                    # every agreement the repository touched (docs/DATA-EVIDENCE.md)
```

## How the code is organised

React renders what the API decided (`src/components/workbench/`, coordinated by `Workbench.tsx`); a typed client
(`src/lib/api.ts`, types generated from the API's OpenAPI document) speaks to thin FastAPI routers
(`backend/app/api`); routes call use cases (`backend/app/application`); a run's stages live in
`backend/app/runs/service.py` and its status rules in `backend/app/runs/status.py`. Ingestion, retrieval, analysis,
verification, memo and the model provider are separate modules, held apart by import contracts (`.importlinter`).
Runs are idempotent on their inputs and immutable once finished, enforced by database triggers. `docs/SYSTEM_MAP.md`
maps every file; the engineering rules are in `CONTRIBUTING.md`.

## Release checklist, as it stands

| Path | State |
|---|---|
| Upload DOCX | works; read as Word shows it with all changes accepted, and the header says how many tracked changes and hidden runs were left out |
| Upload PDF | works as text, each page read by position: columns one after another, tables row by row, invisible text left out and counted; headings need numbering or capitals, otherwise the workspace says sections are approximate |
| Ask, stream stages | works; stages carry the API's own counts and timing; a reconnect is replayed from `Last-Event-ID` |
| Citation verification and navigation | works; every shown quote was located by code, offsets stored; a quote that cannot be found is withheld and the run says so |
| Status rules | code lowers a pass to needs review when it cannot establish it: a period the guidance rules out, a section the document does not have, a quote cut before a qualifier, an obvious polarity mismatch between quote and answer, a quote from text addressed to an AI reader (`docs/RED-TEAM.md`, `docs/LIMITATIONS.md`) |
| Human review | a finding can be confirmed or dismissed under a typed name, undone, and the state survives reload; every decision is a new row. The name is what the browser sent: the application authenticates no one, so it is a recorded label, not proof of who clicked |
| Memo HTML and DOCX | from stored findings, no second model call; the Word file links each citation to a sources table |
| Evidence pack | one zip per run with the original bytes, sections, run record, located spans and a dependency-free `verify.py`; a pack edited anywhere fails it |
| Access | built, off by default: with `WORKBENCH_ACCESS_SECRET` set, every route but health and the access exchange answers 401 without a session from an invite link |
| Hostile files | an entity bomb and deep nesting are refused in under a fiftieth of a second; an external relationship makes no network call (`tests/test_hostile_packages.py`) |
| Failure matrix | provider down, malformed output, malformed and oversized files, memo asked twice, prompt change: one test per row in `backend/tests/test_failure_matrix.py`; the full table is `docs/FAILURE-ENVELOPE.md` |
| Retrieval | BM25 scored against labels, with no model: Recall@6 0.98 on 164 CUAD cases with experts' spans and 0.92 on 38 goldens, measured 2026-10-30 at retrieval-v2, reader v15, alias table fe44dfcfc495, k = 6 (`backend/scripts/results/eval_retrieval-bm25.json`, written by `scripts/eval_retrieval.py --results`); the history is in `docs/RETRIEVAL.md` |
| Batch extraction | a field task over 20 licensed public contracts; first recording 47 of 60 values answered with a verified citation, 0 failures (`docs/BATCH.md`) |
| Performance | 2,001 sections on screen 1.6 s after navigation in the production build (`docs/PERFORMANCE.md`) |
| Dependencies | the backend installs only from `backend/requirements.lock`, every version pinned and checked with `pip-audit` |
| Browser flows | 49 Playwright flows (`e2e/*.spec.ts`) against the production build and the real API, the model's answers replayed |
| Checks | `scripts/release-gate.sh` on a fresh clone of one commit, including the trust fault matrix (17 planted faults, each must be caught) and the 49 browser flows; by hand: the 24 hand mutants and prettier |

## Not here yet

SQLite and BM25 carry the slice. PostgreSQL, pgvector and LangGraph are named in the ADRs (`docs/adr/`) as the
intended shape, each to be added when a measurement on real runs shows the current choice failing. No frontier-model
run, no virtualised document view (not needed below about 5,000 sections), no routing policy until a smaller model is
measured on the golden set (`docs/ROUTING.md`). DOCX text hidden through a character style is still read, and so is
PDF text hidden by a clipping path or an optional-content layer.
