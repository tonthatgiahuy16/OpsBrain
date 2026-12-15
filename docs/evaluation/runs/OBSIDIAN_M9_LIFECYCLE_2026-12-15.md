# M9.6.2 & M9.6.4 Traceability Report — Obsidian Plugin Lifecycle & Failure (2026-12-15)

## 1. Scope & Methodology

- **Goal:** Build a complete traceability matrix covering all functional scenarios (**F01–F15**), failure/lifecycle scenarios (**E01–E15**), and **Session cache** isolation for the Obsidian plugin and backend lifecycle on `opsbrain_test`.
- **Automated Testing Strategy:**
  - **Frontend (`obsidian-plugin/`):** Retained all 54 existing unit tests and added 8 new integration tests in `tests/integration-sidebar-query.test.ts` (6 tests) and `tests/integration-reindex-lifecycle.test.ts` (2 tests), using a mock `obsidian` module hook + DOM shim (`tests/helpers/obsidian-mock.ts`), mocked `requestUrl`, and Node.js mock timers.
  - **Backend (`tests/test_obsidian_lifecycle.py`):** Added 4 integration tests on `opsbrain_test` (`127.0.0.1:5433`) using savepoint rollback so shared test database state remains unmodified.
- **Environment Rules:** Shared services were not stopped, Git state was not modified, and no tokens or secrets were recorded.

---

## 2. Traceability Matrix — Functional Scenarios (F01–F15)

| ID | Scenario | Automated Evidence (Test & File) | Status |
|---|---|---|---|
| **F01** | Sidebar displays active doc (`document_id`, `document_type`, `Reindex` button) | `obsidian-plugin/tests/active-note.test.ts`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F01/F04/F05`) | Pass |
| **F02** | Note missing `document_id` displays warning and skips `GET /documents/{id}` | `obsidian-plugin/tests/active-note.test.ts`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F02/F03`) | Pass |
| **F03** | No active note triggers vault-wide query (omits `context.active_document_id`) | `obsidian-plugin/tests/query-response.test.ts` (`buildQueryRequest omits context`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F02/F03`) | Pass |
| **F04** | Valid eligible document displays `Query ready` badge and `Details` | `obsidian-plugin/tests/document-state.test.ts`; `tests/test_documents_api.py`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F01/F04/F05`) | Pass |
| **F05** | Deprecated document displays `Not eligible` badge and ineligibility reasons | `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F01/F04/F05`); `tests/test_obsidian_lifecycle.py` (`test_f05_deprecated_document_reports_not_eligible`) | Pass |
| **F06** | `Search evidence` (`evidence_only`, `hybrid`, `top_k=5`) | `obsidian-plugin/tests/api-client.test.ts` (`E01/E02/E05`); `tests/test_query_api.py`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F02/F03`) | Pass |
| **F07** | `Ask OpsBrain` returns grounded answer with `[cit_N]` citation chips | `obsidian-plugin/tests/citations.test.ts`; `tests/test_query_api.py`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F06/F07/F08/F09/F10`) | Pass |
| **F08** | Clicking a citation chip scrolls to and highlights the matching source card | `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F06/F07/F08/F09/F10`) | Pass |
| **F09** | `Open source` opens the target note and jumps to the excerpt line | `obsidian-plugin/tests/source-note.test.ts`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F06/F07/F08/F09/F10`) | Pass |
| **F10** | Switching notes after a query preserves results and shows context banner | `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F06/F07/F08/F09/F10`) | Pass |
| **F11** | `abstained` response renders safely per contract without fabricated answers | `obsidian-plugin/tests/api-client.test.ts` (`E06`); `tests/test_query_api.py`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F11/E09`) | Pass |
| **F12** | Reindex submission returns `202` and `job_id` | `obsidian-plugin/tests/api-client.test.ts`; `obsidian-plugin/tests/reindex-controller.test.ts`; `tests/test_reindex_api.py`; `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **F13** | Job polling reflects worker status (`queued` -> `running` -> `completed`) | `obsidian-plugin/tests/reindex-controller.test.ts` (`R09/R10`); `tests/test_reindex_api.py`; `tests/test_obsidian_lifecycle.py`; `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **F14** | Completed reindex refreshes document status via `GET /documents/{id}` | `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` (`F12/F13/F14/F15`); `tests/test_obsidian_lifecycle.py` | Pass |
| **F15** | Already-current document shows `skipped` (`1 skipped (of 1)`), never `rebuilt` | `obsidian-plugin/tests/reindex-job.test.ts`; `tests/test_reindex_worker.py`; `tests/test_obsidian_lifecycle.py`; `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |

---

## 3. Traceability Matrix — Failure, Lifecycle & Session Cache (E01–E15)

| ID | Scenario | Automated Evidence (Test & File) | Status |
|---|---|---|---|
| **E01** | Missing token sends zero authenticated requests to transport | `obsidian-plugin/tests/api-client.test.ts` (`rejects missing token`); `obsidian-plugin/tests/reindex-controller.test.ts` (`R04/R03`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E01/E04/E05/E07`) | Pass |
| **E02** | Invalid Bearer token returns HTTP `401` | `obsidian-plugin/tests/api-client.test.ts` (`E07-E11`); `tests/test_query_api.py` (`test_query_auth_rejects_missing_invalid_and_disabled_local_token`); `tests/test_obsidian_lifecycle.py` (`test_e02_bad_token_returns_401_across_obsidian_endpoints`) | Pass |
| **E03** | Missing capability returns `403` / `404` | `obsidian-plugin/tests/api-client.test.ts`; `tests/test_documents_api.py`; `tests/test_reindex_api.py` (`test_missing_capability_returns_403_and_records_audit`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **E04** | Document not found returns `404` (`Status unavailable (404)`) | `obsidian-plugin/tests/api-client.test.ts`; `tests/test_documents_api.py`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E01/E04/E05/E07`) | Pass |
| **E05** | FastAPI down triggers `network` error and `Retry` button | `obsidian-plugin/tests/api-client.test.ts` (`E12`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E01/E04/E05/E07`) | Pass |
| **E06** | Ollama down returns safe `502`/`503` without leaking evidence | `tests/test_query_api.py` (`test_answer_mode_returns_502_or_503_without_leaking_evidence_on_generation_failure`); `obsidian-plugin/tests/api-client.test.ts` | Pass |
| **E07** | Query timeout clears timer, re-enables controls, and does not hang sidebar | `obsidian-plugin/tests/api-client.test.ts` (`E12`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E01/E04/E05/E07`) | Pass |
| **E08** | Invalid generation displays no answer | `tests/test_query_api.py` (HTTP 502); `obsidian-plugin/tests/query-response.test.ts` (`rejects answered response without answer text`) | Pass |
| **E09** | Invalid citation blocks answer display (`Blocked invalid answer`) | `obsidian-plugin/tests/citations.test.ts` (`A05`/`A06`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`F11/E09`) | Pass |
| **E10** | Worker not running leaves job `queued` (auto-poll pauses after 120s) | `obsidian-plugin/tests/reindex-controller.test.ts` (`pauses automatic polling after maxPollDurationMs`); `tests/test_obsidian_lifecycle.py` (`test_e10_f13_f14_f15_...`) | Pass |
| **E11** | Retry reuses same `Idempotency-Key` with no duplicate job created | `obsidian-plugin/tests/reindex-controller.test.ts` (`R07`); `tests/test_reindex_api.py` (`test_create_and_replay_and_conflict`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **E12** | Switching note mid-request prevents wrong-context overwrite | `obsidian-plugin/tests/reindex-controller.test.ts`; `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E12/E13/E14`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **E13** | Changing token mid-query ignores stale response | `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E12/E13/E14`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **E14** | Closing sidebar clears timers and drops late responses | `obsidian-plugin/tests/reindex-controller.test.ts` (`R13/R14/R15`); `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E12/E13/E14`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` | Pass |
| **E15** | Version change during rebuild prevents activation of old-version derived data | `tests/test_derived_set_activation.py` (`test_activation_rejects_non_current_version_without_changing_active_set`); `tests/test_reindex_worker.py` (`test_worker_skips_when_source_version_is_stale`); `tests/test_obsidian_lifecycle.py` (`test_e15_version_change_during_rebuild_does_not_activate_old_version`) | Pass |
| **Session Cache** | Token change clears prior identity's results, question text, and saved job states | `obsidian-plugin/tests/integration-sidebar-query.test.ts` (`E12/E13/E14 & session cache`); `obsidian-plugin/tests/integration-reindex-lifecycle.test.ts` (`resetSessionState`) | Pass |

---

## 4. Verification Command Outputs (Evidence)

- **Plugin build (`cd obsidian-plugin; npm run build`):** `tsc -noEmit -skipLibCheck && node esbuild.config.mjs production` — succeeded (`exit code 0`).
- **Plugin tests (`cd obsidian-plugin; npm test`):** **`62 passed, 0 failed`** (`duration_ms 2223.4425`).
- **Backend pytest (`Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue; .\.venv\Scripts\python.exe -m pytest tests/test_obsidian_lifecycle.py tests/test_documents_api.py tests/test_reindex_api.py tests/test_derived_set_activation.py -q`):** **`29 passed, 1 skipped in 19.68s`** on `opsbrain_test` (`tests/test_obsidian_lifecycle.py`: **`4 passed in 2.00s`**; 1 skipped is the concurrency test in `test_reindex_api.py` when `CONCURRENCY_TEST_DATABASE_URL` is unset).
