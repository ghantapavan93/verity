# The demo video, mapped to the code

The video opens on one question: **does the quoted text actually support the AI's answer?** Verity keeps two checks
apart. Code verifies that a quote **exists** in the contract, word for word. Whether the quote supports the
**interpretation** is the model's reading, and the screen says so, unless code sees a reason to doubt it, in which case
code lowers the status and names the reason. That doubt is a heuristic guard on word lists, not semantic verification:
code checks that a quote exists and that obvious polarity agrees, while a human decides whether the quote supports the
answer.

- **Recorded on:** 2026-12-07, Windows 11, Chromium (Playwright 1.63), on code identical to this repository's (check
  with `git rev-parse HEAD:<path>`; the first 12 characters match). The page is laid out at 1280×720 and the edit
  scales it to 1920×1080, so text reads at 150% and a frame shown 1280 wide is the page pixel for pixel.

  | Path | Git object |
  |---|---|
  | `backend/app` | `ae336f5c67ab` |
  | `backend/scripts` | `8f1342494485` |
  | `src` | `79424402b37a` |
  | `scripts` | `22a2190fe2e0` |
  | `public` | `7b4f608ec590` |
  | `package-lock.json` | `f953da8ff4fd` |
  | `next.config.ts` | `9531563266fc` |

  The published `package-lock.json` is `93b6c8c3c512`: it adds one entry, `@emnapi/core`, that npm 10 on the Linux CI requires and the npm 11 that wrote the lock had left out. No package version changed.

- **File:** `verity-demo.mp4`, H.264, 1920×1080, 30 fps, 70 s, no audio. Hosted as a release asset (tag `demo-v1`),
  not in the repository.
- **Contract:** `scripts/demo/supply-agreement-synthetic.txt`, a synthetic supply agreement with fictional parties,
  written for the demo.
- **Re-record:**

  ```bash
  # backend venv and npm ci as in the README; Ollama serving qwen3:8b; ports 8201 and 3201 free
  NEXT_PUBLIC_API_URL=http://127.0.0.1:8201 NEXT_DIST_DIR=.next-demo npx next build
  node scripts/record_demo.mjs --out demo-out --ffmpeg <path to ffmpeg>
  ```

  The script starts its own API and interface on those ports, with a fresh store in a temporary folder, and stops them
  when it is done. `demo-out/timeline.json` records the run ids, the model's measured time and every cut.

## Live, recorded, scripted

| Step | Source of the model's answer | On screen |
|---|---|---|
| First question | **Live**: qwen3:8b through Ollama on the recording laptop's GPU, during the recording | a running timer while the model works; the wait (35 s) is cut to about 4.5 s, and the caption says so |
| Second question | **Scripted**: `backend/scripts/demo_red_team_api.py`, the red-team adversary from `backend/tests/test_cut_and_slight_quotes.py`. It quotes the liability sentence whole, "not" included, and claims the opposite | a caption says the answer is scripted, not a live model; the run's model is recorded and shown as `red-team-script`; a label, "SCRIPTED ANSWER · red-team model, not a live model", stays at the top right of the contract for the whole step |

Everything after the model's text is the product as it ships, in both steps: the same API, SQLite store, verifier and
policy. No step replays a recorded live answer. The only edits are the blank page loads trimmed from the start of each
segment and the labelled cut in the first wait.

## Step by step

| # | Behaviour shown | Code | API | Tests | Decision and limit |
|---|---|---|---|---|---|
| 1 | The first screen states the problem: an answer, and who decided each part of it | `src/components/workbench/landing/Landing.tsx` | `GET /api/health` | `src/components/workbench/landing/Landing.test.tsx`; `e2e/workbench.spec.ts` | The landing lists the four layers (model, code, code, person) the rest of the video shows |
| 2 | A contract is added and read into 11 numbered sections, stored with its SHA-256 | `backend/app/api/documents.py:87`; `backend/app/ingest/` | `POST /api/documents` | `backend/tests/test_api_flow.py`; `e2e/critical.spec.ts` (malformed and mislabelled files refused) | The reader keeps the text verbatim so every highlight is an offset into it. Text-layer PDFs only; no OCR |
| 3 | A question starts a run; its stages arrive from the API | `backend/app/api/runs.py:281`; `backend/app/runs/service.py:380` (`execute_run`) | `POST /api/runs`, `GET /api/runs/{id}/events` | `e2e/critical.spec.ts` (a reload mid-run reattaches) | One retrieval (BM25, six sections plus up to two the contract points to), one model call plus at most one schema retry. Up to about three minutes on a laptop GPU (17 to 197 s measured); 35 s in this recording |
| 4 | The live answer: "Supplier is not liable…", status **Model's answer**. Quote row: **Code** found it word for word. Supports it?: **Model**, not checked by code | `backend/app/verify/spans.py:447` (`locate`); `backend/app/runs/service.py:160` (`verify_evidence`); `src/lib/checks.ts:58-77` | `GET /api/runs/{id}/detail` | `backend/tests/test_spans.py`, `backend/tests/test_spans_properties.py` (a changed digit or word is not found) | A quote that cannot be found is withheld, never shown as evidence. Finding a quote does not show that it supports the answer |
| 5 | **View in document**: the paper scrolls to §6 and marks the exact characters | `src/components/workbench/assistant/FindingCard.tsx:136` | stored offsets in the run detail | `e2e/workbench.spec.ts` ("a question ends in a finding whose citation opens the document's own text") | The mark comes from offsets the verifier stored, not from a page number |
| 6 | The evidence drawer in four layers: model proposed, source, code, person | `src/components/workbench/assistant/EvidenceDrawer.tsx` (`layer-model` :242, `layer-source` :328, `layer-code` :407, `layer-human` :550) | `GET /api/runs/{id}/explanation` | `src/components/workbench/assistant/EvidenceDrawer.test.tsx`; `e2e/defects.spec.ts` | Each layer reads the run's record; the interface decides nothing |
| 7 | A person confirms the live finding under a name | `EvidenceDrawer.tsx:508` (`HumanLayer`); `backend/app/api/findings.py:24` | `POST /api/findings/{id}/review` | `backend/tests/test_review_concurrency.py` (a stale decision is refused, 409) | Reviews are append-only; the finished run itself cannot change (`backend/app/db.py:329`, a trigger; `backend/tests/test_store_schema.py:113`) |
| 8 | The scripted answer: "Supplier is liable…", quoting the whole sentence "Supplier shall not be liable for any indirect or consequential damages arising from late delivery." | `backend/scripts/demo_red_team_api.py` | `POST /api/runs` | `backend/tests/test_cut_and_slight_quotes.py:602` (probe A, the same case end to end) | Scripted, and labelled so: a caption says so first, and a label, "SCRIPTED ANSWER · red-team model, not a live model", stays at the top right of the contract for the whole scripted part. A live model rarely produces this on request; the red-team audit of 2026-12-06 produced it with a scripted model ([RED-TEAM.md](RED-TEAM.md)) |
| 9 | The quote verifies (it exists), but the status is **Needs review**, set by code: "a verified quote says “not … liable” and the answer states “liable” with no negation: they point opposite ways". A caption says what code checks and that a person decides | `backend/app/runs/status.py:1235` (`check_polarity`), `:1061` (`governed`), clauses from `backend/app/runs/clauses.py`; the cut check beside it, `:726` (`cut_beside`), `:821` (`check_cuts`); the instruction check, `:961` (`check_instruction`); each called through `:225` (`lower`, which refuses any move but down) at `backend/app/runs/service.py:586-589` | `GET /api/runs/{id}/detail`: `status: needs_review`, `statusSource: position_check`, `decidedBy: code` | `test_cut_and_slight_quotes.py`: 30 polarity cases and 25 controls, 24 cut cases and 14 controls, Hypothesis properties, 7 audit cases through the API; `test_policy_v21_instruction.py`: the answer read clause by clause, and quotes from text addressed to an AI reader; `test_policy_v22_review4.py` and `test_status_order.py`: the fourth review's probes, and the order as a property; `test_policy_v23_review5.py` and `test_guard_corpus.py`: the fifth review's probes, and 190 author-written cases against a baseline | Policy `policy-v23`. A heuristic guard on word lists, not semantic verification: an answer that inverts a clause without a negation word, or a right quote given to the wrong party, is not caught ([LIMITATIONS.md](LIMITATIONS.md)) |
| 10 | A person dismisses the misleading finding; the video ends on the drawer with the decision recorded under the reviewer's name | `HumanLayer` (`EvidenceDrawer.tsx:508`); `backend/app/api/findings.py:24` | `POST /api/findings/{id}/review` | `backend/tests/test_review_concurrency.py`; `e2e/workbench.spec.ts` ("Findings and Runs show the record") | Code can lower a status, never raise one; the final decision is a person's |

## DB behaviour behind the video

Each run is a row with its stages, findings and evidence spans (offsets, method, verified flag), keyed by a fingerprint
of its inputs (document, guidance, question, prompt hash, model, decoding options). Once a run finishes, SQLite triggers
refuse any update or delete of it or its findings (`backend/app/db.py:305-331`). A review is a new row in an
append-only table that names the reviewer and the review state it was made against.
