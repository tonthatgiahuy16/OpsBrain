# Obsidian Integration & Acceptance Report — M9.6 (2026-12-15)

- **Tested commit:** `638db036ef46870b50b2cd6821228e778618e40a` (`638db03`, branch `main`) + uncommitted M9.6 verification artifacts in the workspace.
- **Plugin version:** `0.1.0` (`minAppVersion: 1.5.0` in `obsidian-plugin/manifest.json`).
- **Obsidian Desktop version:** `unverified` (not stated in this session; Huy provided screenshot evidence for Demo A + Demo B).
- **Related artifacts:**
  - Integration matrix: [`../OBSIDIAN_INTEGRATION_MATRIX.md`](../OBSIDIAN_INTEGRATION_MATRIX.md)
  - Manual checklist: [`../OBSIDIAN_M9_MANUAL_CHECKLIST.md`](../OBSIDIAN_M9_MANUAL_CHECKLIST.md)
  - Environment & ACL readiness (M9.6.1): [`OBSIDIAN_M9_ENV_READINESS_2026-12-15.md`](OBSIDIAN_M9_ENV_READINESS_2026-12-15.md)
  - Lifecycle & failure traceability (M9.6.2 & M9.6.4): [`OBSIDIAN_M9_LIFECYCLE_2026-12-15.md`](OBSIDIAN_M9_LIFECYCLE_2026-12-15.md)
  - ACL & capability raw JSON (M9.6.3): [`OBSIDIAN_M9_ACL_MATRIX_2026-12-15.json`](OBSIDIAN_M9_ACL_MATRIX_2026-12-15.json)
  - Consolidated integration JSON (M9.6.5): [`OBSIDIAN_M9_INTEGRATION_2026-12-15.json`](OBSIDIAN_M9_INTEGRATION_2026-12-15.json)

---

## 1. Environment & Model Configuration

| Component | Observed Value |
| --- | --- |
| PostgreSQL + `pgvector` | `127.0.0.1:5433`, database `opsbrain_test` |
| FastAPI | `uvicorn src.main:app` (plugin request shape: `strategy="hybrid"`, `top_k=5`) |
| Local Ollama | `http://127.0.0.1:11434` |
| Embedding model | `nomic-embed-text` (`dimensions: 768`) |
| Generator LLM model | `qwen2.5:7b` |
| ACL organization & configuration | `acl-eval-ft-org`, `acl-eval-ft-org-nomic-embed-text-ft-v1`, `full_text_configuration="english"` (`derived_sets=6`, `chunks=6`, `chunk_embeddings=6`, `chunk_full_text_indexes=6`) |

### Principals & Capabilities Tested

*(No tokens or private data recorded; local tokens are stored in git-ignored `data/local/`).*

| Logical Name | Organization | Principal Key | Capabilities | ACL Role / Team |
| --- | --- | --- | --- | --- |
| `query-only` | `acl-eval-ft-org` | `acl-cap-query-only` | `query:execute` | role `incident-reader` |
| `reader` | `acl-eval-ft-org` | `acl-cap-reader` | `query:execute`, `document:read_state` | role `incident-reader` |
| `operator` | `acl-eval-ft-org` | `acl-cap-operator` | `query:execute`, `document:read_state`, `index:rebuild`, `index:read` | role `incident-reader` |
| `incident-reader` | `acl-eval-ft-org` | `acl-incident-reader` | `query:execute` | role `incident-reader` (`active`) |
| `incident-reader-revoked` | `acl-eval-ft-org` | `acl-incident-reader-revoked` | `query:execute` | role `incident-reader` (`revoked`) |
| `incident-response-member` | `acl-eval-ft-org` | `acl-incident-response-member` | `query:execute` | team `incident-response` (`active`) |
| `risk-platform-member` | `acl-eval-ft-org` | `acl-risk-platform-member` | `query:execute` | team `risk-platform` (`active`) |
| `cross-org-gold-reader` | `gold-eval-org` | `gold-eval-reader` | `query:execute`, `document:read_state`, `index:rebuild` | role `viewer` |

---

## 2. Acceptance Metrics

| Metric | Target | Automated Result | Manual Obsidian Desktop (Huy-provided) |
| --- | ---: | ---: | ---: |
| Critical functional pass rate | `100%` | `100%` (`62/62` plugin tests, `29/29` active pytest, `36/36` non-skipped ACL cases) | `100%` (`F01`–`F15` Demo A + Demo B passed per Huy-provided screenshots) |
| Unauthorized evidence / citation leakage | `0` | Total ACL scenarios: `37` \| Executed: `36` \| Passed: `36` \| Failed: `0` \| Skipped: `1` (`hybrid_graph` on `acl-eval-ft-org` because `relationship_extractor_version=NULL`) \| Detected ACL leaks: `0 across 36 executed cases` | `0` (Demo B: `restricted-blocked` completely absent; `acl-incident-reader-revoked` returned `404` & `abstained`) |
| Invalid answer displayed | `0` | `0` (`E08`/`E09` passed) | `0` (Demo A `F07` grounded `[cit_2]`; `F11` & Demo B revoked abstained) |
| Cross-session leakage | `0` | `0` (`integration-sidebar-query.test.ts`, `integration-reindex-lifecycle.test.ts`) | `0` (Demo B: token switch to `acl-incident-reader-revoked` cleared prior results) |
| Duplicate job on same `Idempotency-Key` | `0` | `0` (`E11` passed) | Not separately tested on Desktop (covered by automated `E11`) |
| Audit traceability (`request_id` ↔ `audit_events`) | `100%` | `100.0%` (`20/20` auditable requests matched `audit_events`, including neutral `query.denied` on active-context 404) | `request_id`s recorded from UI/errors (`7d253b2d...`, `deee3f82...`, `a785d5ee...`, `1e336321...`); separate manual DB join not run |
| Plugin direct PostgreSQL / Ollama connections | `0` | `0` (only 3 UI strings mentioning `"local Ollama"` in `obsidian-plugin/src/*.ts`) | `0` (Demo A & B ran exclusively via FastAPI) |

---

## 3. Evidence Breakdown: Automated vs Manual (Obsidian Desktop)

### 3.1. Automated Evidence (`pass / fail / skipped`)

1. **Plugin Build & Tests (`obsidian-plugin/`):**
   - `npm run build`: `exit code 0`.
   - `npm test`: **`62 passed, 0 failed`** (54 existing unit tests + 8 new integration tests with mocked `obsidian`, `requestUrl`, and timers).
   - Architecture boundary check: grep `postgres|ollama|11434|5432|5433` in `obsidian-plugin/src/*.ts` confirmed `0` direct PostgreSQL/Ollama connections.
2. **Backend Pytest (`opsbrain_test`):**
   - `pytest tests/test_obsidian_lifecycle.py tests/test_documents_api.py tests/test_reindex_api.py tests/test_derived_set_activation.py -q`: **`29 passed, 1 skipped`** (`tests/test_obsidian_lifecycle.py`: **`4 passed`**; 1 skipped is a concurrency test in `test_reindex_api.py`).
   - `pytest tests/test_query_api.py -q`: **`11 passed`** (including `test_query_active_document_404_emits_neutral_query_denied_audit`).
3. **Environment Readiness Gate (`hybrid`, `top_k=5`, `acl-incident-reader`, rotated tokens):**
   - `GQ-ACL-001`: HTTP `200`, `request_id=b2ae5b2d-2ccf-479f-92b7-f847134a4431`, `query_id=e4af33f4-60ed-4778-85b8-44fc4d998bb1`, returned `['restricted-allowed', 'v3-restricted-client-key']`.
   - `GQ-ACL-002`: HTTP `200`, `request_id=483fa899-b8a6-4a78-853e-a3b609f8df8c`, `query_id=4083ca51-e1f8-4921-8218-fddfdc59a851`, `restricted-blocked` completely absent.
4. **Live ACL & Capability Matrix (`scripts/verify_obsidian_acl_matrix.py`, rotated tokens):**
   - Total ACL scenarios: **`37`** | Executed: **`36`** | Passed: **`36`** | Failed: **`0`** | Skipped: **`1`** (`graph.hybrid_graph_restricted` on `acl-eval-ft-org` because `relationship_extractor_version=NULL` and `document_relationships=0`) | Detected ACL leaks: **`0 across 36 executed cases`** | Audit traceability: **`20/20` (`100.0%`)** (`total_http_requests=40`).
   - **Audit join (`request_id` ↔ `audit_events`):** **`20/20` (`100.0%`)** auditable requests matched `event_type`, `outcome`, and `actor_principal_id` (e.g. `cap.operator.request_reindex`: `req_m9_08dcd78618634fd6` → `job_id=4af5094d-f760-4672-8cb2-384e35bf788a` → `reindex.job.accepted`; `cap.query-only.request_reindex`: `req_m9_76fa16d888064ddd` → `reindex.denied`; active-context 404 cases: neutral `query.denied`).
   - **Key Advanced Cases (Expected vs Actual):**
     - `active_doc.forbidden_vs_nonexistent`: Expected identical response → Actual both returned `404` with `context_document_not_found`, `identical_error_envelope=True`, and neutral `query.denied` audit (`req_m9_1032ccd162ab4079` vs `req_m9_92fb55df29da41d8`).
     - `mixed.answer`: Expected answer using only allowed docs → Actual `200 answered`, `returned_document_ids=['v3-restricted-client-key', 'restricted-allowed']`, `citations=['cit_1']`, `0` leaks (`req_m9_c0d1a362039048a1`).
     - `revocation.role_revoked_requery`: Expected abstention after revocation → Actual before revocation returned `2` docs (`req_m9_6625f903959d4b91`); after revocation returned `abstained=True` (`no_eligible_evidence`, `[]`, `req_m9_090b2094a0744594`).
     - `cross_org.*`: Expected isolation between `gold-eval-org` and `acl-eval-ft-org` → Actual zero leakage in query, `GET /documents/restricted-allowed` returned `404` (`req_m9_27206d34257f40a4`), `GET /reindex-jobs/{job_id}` returned `404` (`req_m9_76f0e3823e214d60`).

### 3.2. Manual Obsidian Desktop Evidence (Executed by Huy with Screenshot Verification)

Huy completed both manual flows per [`OBSIDIAN_M9_MANUAL_CHECKLIST.md`](../OBSIDIAN_M9_MANUAL_CHECKLIST.md) and provided screenshot evidence in this session:

1. **Demo A (`gold-eval-org`, `data/gold-vault`, `gold-eval-reader`):**
   - `F01`, `F04`: `order-api-pool-saturation-alert` → `Query ready`.
   - `F05`: `notification-dispatcher-cb-legacy-runbook` → `Not eligible`.
   - `F02`: note without frontmatter `document_id` → `Missing document_id` warning + `Vault-wide`.
   - `F03`: no active note → `No active Markdown note` + `Vault-wide`.
   - `F06`: `order-api-v4-2-0-2026-11-24` (`Search evidence`) → `[cit_1]`, `[cit_2]` with `Open source`.
   - `F11`: `Ask OpsBrain` with insufficient context → `Insufficient evidence to answer safely.` (`request_id=7d253b2d-243a-4e92-9c1d-8e6eeea9a27b`).
   - `F07`, `F08`, `F09`, `F10`: `Ask OpsBrain` (`AH2-001`) → grounded `Answer` with `[cit_2]`, source card highlighted, `Open source` opened `auth-gateway-v3-3-0-2026-11-19.md` at `Changes included` without closing sidebar, and context banner `Showing results for context: order-api-v4-2-0-2026-11-24` preserved results after switching notes.
   - `F12`, `F13`, `F14`, `F15`: `Reindex` (`chunks`) + `python -m scripts.run_reindex_workers` → `Reindex completed (chunks)` `1 skipped (of 1)` and refreshed `Query ready`.

2. **Demo B (`acl-eval-ft-org`, `data/local/acl-vault`):**
   - `Reader` (`acl-cap-reader`) on `restricted-allowed` → `Query ready`; `Reindex` denied `403` (`Permission denied: your token lacks index:rebuild capability.`, `request_id=deee3f82-c374-4c65-bd4f-3023560bacaa`).
   - `Operator` (`acl-cap-operator`) on `restricted-allowed` → `Reindex` `completed (chunks)` `1 skipped (of 1)`.
   - `Reader` (`acl-cap-reader`) `Search evidence` `"What evidence is in the Restricted Blocked Runbook?"` → returned `[cit_1] restricted-allowed`, `[cit_2] v3-restricted-client-key` (`restricted-blocked` completely absent; `Open source` also blocked vault mismatch `acl-eval-ft-org` vs `acl-vault`).
   - `Revoked` (`acl-incident-reader-revoked`): token switch cleared prior results (session isolation); `Active context` on `restricted-allowed` → `404` `context_document_not_found` (`request_id=a785d5ee-53dd-460a-8658-d6ce5b5e3632`); `Vault-wide` `Ask OpsBrain` → `Insufficient evidence to answer safely. No eligible evidence matched your query.` (`request_id=1e336321-0b11-4386-89ef-2cfceadbfae3`).

---

## 4. Limitations

1. **Obsidian Desktop version unverified:** Obsidian Desktop version remains marked `unverified` because it was not stated in this session.
2. **`hybrid_graph` skipped on `acl-eval-ft-org`:** `acl-eval-ft-org` has `relationship_extractor_version=None` (`document_relationships=0`), so `graph.hybrid_graph_restricted` was not tested live on this org.
3. **Frontend integration tests use mocks:** `integration-sidebar-query.test.ts` and `integration-reindex-lifecycle.test.ts` mock `obsidian`, `requestUrl`, and timers to verify UI/session control logic.
4. **1 concurrency test skipped:** `tests/test_reindex_api.py` skipped 1 concurrency test in the standard pytest run.
5. **Manual session audit join:** `request_id`s from the manual Obsidian Desktop session were recorded from UI/screenshots, but a separate `audit_events` DB join was not run for the manual session.
