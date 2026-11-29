# Roof Reliability Implementation Plan

> Execute inline in this chat. The user has authorized the four fixes. Preserve the original failed tasks as evidence; use a new acceptance task for model runs.

**Goal:** Correctly bound roof-strength clauses, compare complete tables and coordinated requirements, and return grounded recheck proposals without numeric formatting failures.

**Architecture:** Deterministic scope and logical evidence assembly precede the existing model stages. Coherent neighborhoods and a verified coordination stage supply synthesis. A shared numeric/citation contract supports initial analysis and rechecks.

**Tech Stack:** Existing Python/FastAPI/SQLite/PyMuPDF, Vue, HTTPX and configured AIHubMix models.

## 1. Scoped clauses

- [x] Add real-PDF regression cases in `tests/test_roof_scope.py`: automatic G.1/4.4.1, cross-page continuation, no G.2/4.4.2/4.5, and manual roots on a shared page.
- [x] Extend `backend/analysis.py` automatic profiles with bounded appendix roots and manual section selectors; preserve MPDB and side behavior.
- [x] Add validated section selectors to `backend/main.py`, and roof/manual controls to `frontend/src/App.vue`.
- [x] Run `python -m unittest discover -s tests -p test_roof_scope.py -v`, then scoped existing parser regressions.

## 2. Logical tables and context

- [x] Create `backend/table_evidence.py` with caption/owner/adjacent-page linking and row provenance. Test the actual table4-40 three continuation rows and rejection of table4-41.
- [x] Integrate scoped logical tables into `backend/corpus_evidence.py` and original-page inspection; exclude unrelated whole-page tables from model context.
- [x] Add coherent parent/child/opposite-version neighborhoods and header-only exclusions to corpus assembly; use deduplicated source budgets for batches.
- [x] Preserve sufficient old俯仰角/整备状态 and both new split压板 clauses in every related comparison; verify bounded large inputs.

## 3. Coordination and recheck validation

- [x] Add fixtures reproducing the old/new decimal and table-row failures before implementing numeric normalization and actionable errors.
- [x] Add a bounded, source-verified pre-synthesis coordination pass with stable IDs, complete unit coverage and checkpoint persistence; keep original batch findings.
- [x] Exclude runtime cache-hit flags from semantic fingerprints so recovery reuses validated work.
- [x] Include question page/table/section hints in `backend/reanalysis_service.py` retrieval; share logical tables and numeric contracts.
- [x] Preserve strong evidence/side/revision rules, explicit adoption and unresolved provenance; run initial/recheck API contracts.

## 4. Actual acceptance

- [x] Run the existing full tests and build the frontend once changes stabilize.
- [x] Create an independent complete roof-strength task using the same source PDFs, run actual models, compare each baseline item and record all remaining issues.
- [x] Run a real cross-page table recheck and inspect adoption readiness without changing original task reviews.
- [x] Regress MPDB and side scopes; audit original task/review and original-file preservation.
- [x] Update acceptance docs, commit/push, then deploy the verified code and build. Record actual server availability, not just process creation.


Verified 2026-11-29. Evidence: `docs/verification/roof-reliability-20261129.json`. 97 tests and production build passed; actual roof analysis/recheck, all layouts and 19-slide export inspected, browser export downloaded, original 18 tasks and 77 archived documents preserved. Code pushed on `codex/roof-reliability-template-20261129`; service verified on port 8768.
