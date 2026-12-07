# Engineering rules

The rules this repository is built under, for anyone changing it. Start with `docs/SYSTEM_MAP.md`: every subsystem,
where it lives and how a question moves through them.

## Who owns what

Where responsibility lives is binding: the model proposes, deterministic code verifies, the database freezes a finished
run. The rule under everything: a finding may come from the model; a claim that its evidence is verified may only come
from deterministic code. Every sophisticated component earns its existence with a measured failure it fixes or an
explicit requirement from the product.

| Next.js and React own | FastAPI and the application layer own |
|---|---|
| presentation, interaction, URL state, SSE consumption, document rendering, motion, the command palette | run creation, retrieval, model invocation, verification, finding decisions, idempotency, memo generation, persistence |

Framework conventions decide how Next.js code is written; they never move domain truth, evidence verification,
persistence rules, model behaviour or a legal or business decision into a React component, a Server Component, a Route
Handler, a Server Action, middleware or any other framework primitive. What a framework can do does not decide who owns
it. Before introducing a new Next.js primitive:

1. Read the installed-version documentation for it (`node_modules/next/dist/docs/`, the version `package.json` pins).
2. Name the application responsibility it would serve.
3. Confirm that responsibility does not already belong to the FastAPI or application layer.
4. Prefer the smallest framework mechanism that keeps the ownership boundaries above.

For other libraries (Playwright, FastAPI, SQLAlchemy, pydantic), the documentation of the pinned version is the
authority.

## Fixed decisions

- The visual system is frozen (`src/app/globals.css`). No theme switching, no extra pages, no dashboard cards, no
  marketing content, no agent diagrams, no onboarding tours.
- Dependencies are earned. No Postgres, pgvector, LangGraph, queues or agents without a measurement that shows the
  current choice failing, stated in the commit that adds it.
- The primary path is never mocked. Fake providers live in `backend/tests`, with one exception: the record/replay
  provider in `backend/app/providers/replay.py`, chosen only by `WORKBENCH_PROVIDER=record|replay`, never by default, so
  the browser flows run without a GPU. Nothing else in `app/` may answer for the model.
- The backend schema is the source of truth for types. After changing `backend/app/schemas.py`, run
  `python backend/scripts/export_openapi.py` then `npm run api:types`, and commit both generated files.
- Identity goes through `backend/app/hashing.py`. A test fails otherwise.
- A version of the policy, the verifier or retrieval changes only by hand: `backend/tests/test_semantic_versions.py`
  fails until the version is bumped or the fingerprint re-recorded with a reason.
- A check that can change a finding's status after the verifier is called through `lower`
  (`backend/app/runs/status.py`), never directly: it hands a withheld finding to no check and stops the run if a check
  moves a status left along pass, "missing", needs review, withheld. `backend/tests/test_status_order.py` lists every
  check; a new one goes there too.
- A change to a guard is scored on the guard corpus (`python backend/scripts/score_guards.py`, `docs/GUARD-CORPUS.md`).
  CI fails when a case the committed baseline scored right is now scored wrong. A change that scores more writes a new
  baseline with `--write-baseline`, and README and the first screen then state the new numbers. New cases are written
  and committed before the code runs on them.
- A prompt or retrieval change is judged by the golden set (`docs/GOLDENS.md`): keep it only if the set moves in its
  favour.
- Commits and pushes are the owner's.

## Checks before a change is done

The release gate, `scripts/release-gate.sh`, runs most of them on a fresh clone; `docs/STATUS.md` says which it does
not.

```
cd backend && python -m ruff format --check . && python -m ruff check . && python -m mypy && python -m pytest -q
npm run typecheck && npm run lint && npm run format:check && npm test
npm run e2e   # browser flows: builds the interface, replays the model's recorded answers; about three minutes
```

Record each decision, with the measurement behind it, in its commit message. Keep `docs/STATUS.md` true:
`backend/tests/test_docs_claims.py` holds its counts and versions to the code.
