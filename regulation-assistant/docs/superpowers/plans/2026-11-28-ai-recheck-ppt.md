# AI Recheck and Review PPT Implementation Plan

> **For agentic workers:** Execute inline in this chat, task by task; preserve the current user's data. User has authorized both stages. The existing A workbench is the visual reference.

**Goal:** Engineers can ask AI to recheck a disputed interpretation against archived evidence, choose whether to adopt it, and export the current reviewed interpretation as an editable presentation using a reusable template.

**Architecture:** Separate immutable model proposals from effective reviewed conclusions. SQLite task transactions own state transitions; background jobs perform evidence retrieval and model work outside transactions. The presentation exporter uses the same effective conclusions as the UI and a versioned local template asset.

**Tech Stack:** Existing FastAPI, SQLite, PyMuPDF, HTTPX, Vue 3; bundled Artifact Tool for reusable template authoring; existing presentation runtime for filling the local template.

## 1. Evidence and model contracts

- [x] Create `backend/document_evidence.py`: collect bounded physical pages, native tables, text quality flags, and rendered page inputs; never modify archived files.
- [x] Extend `backend/interpretation.py` model transport to accept optional image inputs and per-call model overrides without exposing secrets; verify the chosen vision model with the provider's model catalog.
- [x] Create `backend/reanalysis.py`: validated proposal schema, scoped corpus retrieval, numeric and quote validation, persisted idempotent job start and decision transitions.
- [x] Add `tests/test_reanalysis.py` covering duplicate requests, invalid evidence, technical/editorial classification, stale revisions, failed jobs, and non-destructive adoption.

Run `& .\.venv\Scripts\python.exe -m unittest discover -s tests -p test_reanalysis.py -v`; assertions include original summary unchanged, effective summary updated only on explicit adoption, and open question retained until confirmation.

## 2. Persisted API and effective conclusions

- [x] Create `backend/effective.py` as the single read adapter for human overrides and adopted proposals; integrate overview generation.
- [x] Add start, read and decision endpoints before the static mount in `backend/main.py`. Bind every write to run/item/question revisions, preserve saved data on interrupted jobs, and recover running jobs as failed at startup.
- [x] Verify SQLite rollback and same-request retry with FastAPI TestClient in an isolated temporary data directory.

## 3. Workbench integration

- [x] Create `frontend/src/ReanalysisPanel.vue`: start, real progress, error/retry, candidate/current comparison, citations, retain/adopt and stale-result feedback.
- [x] Integrate the component into the current detail flow and question list in `InterpretationView.vue`; poll live jobs using the existing composable, keep draft protection and shared review progress.
- [x] Use effective finding/evidence/impact/classification fields throughout the UI; changes remain pending until engineer confirmation.

Run `npm.cmd --prefix frontend run build`; inspect desktop and narrow layouts, refresh while running, retained drafts, and actual network failure states.

## 4. Reusable presentation template and exporter

- [x] Author a versioned local template with cover, overview, key changes, topic, comparison, parameter, evidence and open-issues layouts. Preserve editable text and tables; use original PDF visuals.
- [x] Create `backend/interpretation_exports.py`: snapshot effective conclusions, filter export scope, paginate long content, copy/fill named template layouts, embed relevant original-page crops, attach source and revision provenance.
- [x] Add template download and new interpretation PPT export endpoints and a compact export dialog. Label legacy exports independently.
- [x] Add `tests/test_interpretation_exports.py` checking that corrected summaries override originals, confirmed-only excludes pending items, both scopes preserve unresolved issues, editable shapes/tables exist, and all text survives pagination.

Render the reusable template and real exported decks; inspect every layout, long-content pages and evidence crops. Template assets, generator source and usage docs are committed; rendered temporary artifacts stay in ignored data directories.

## 5. Real-sample acceptance and delivery

- [x] Clone the archived real MPDB task into an isolated acceptance data directory; preserve document hashes and original review state.
- [x] Run live text and visual rechecks against mass, references, table, formula and cross-page samples. Record actual model outputs and remaining uncertainties; do not invent a manually verified department baseline.
- [x] Use approved original PDF evidence to check key-change coverage and false editorial classification; run the full existing regression suite and new contracts.
- [x] Render actual current-interpretation PPT, inspect editability and source provenance, and verify browser download and template reuse.
- [x] Update README/product/design/acceptance records; source, reusable assets and real-sample evidence are ready for commit.
- [x] Commit and push the source and reusable assets to the private feature branch. Implementation commit `2aa1f9f` is present on `origin/codex/ai-recheck-ppt-20261128`; 82 tests and the staged frontend build pass.
- [x] User closed the old service; rebuilt the normal frontend and started the updated service on 8768. Verified current frontend, model configuration, original task, template download, native PPT export and browser recheck/export entry points. Original conclusions, questions and review history are preserved; only normal reading metrics changed. No acceptance review records were transferred.

Excel output, expert accounts, knowledge-library integration and automated specialist signoff remain outside this implementation.
