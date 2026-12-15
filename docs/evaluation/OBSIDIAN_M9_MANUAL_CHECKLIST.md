# Obsidian Desktop Manual Verification Checklist — OpsBrain M9

> [!IMPORTANT]
> **Security:** Never record real Bearer tokens in this document, evaluation reports, logs, or screenshots. Mask or hide the token field whenever capturing Settings screenshots.

> [!NOTE]
> **Organization & Vault Separation:** `gold-eval-org` (`data/gold-vault`) and `acl-eval-ft-org` (`tests/fixtures`) are independent organizations. Do not use an `acl-eval-ft-org` token against `gold-vault` notes (cross-organization requests return `404` or no results).

---

## 1. Shared Environment Setup

1. Ensure PostgreSQL `opsbrain_test` (`127.0.0.1:5433`) is running with both `gold-eval-org` and `acl-eval-ft-org` seeded.
2. Start local Ollama with `qwen2.5:7b` and `nomic-embed-text`.
3. Start local FastAPI on `http://127.0.0.1:8000` with `LOCAL_QUERY_TOKEN_MAP_JSON` loaded from git-ignored `data/local/`.
4. Build the latest plugin in `obsidian-plugin/`: `npm run build`.

---

## 2. Demo A — Gold Vault (`gold-eval-org`, vault `data/gold-vault`)

- **Obsidian Desktop Vault:** `data/gold-vault`
- **Organization:** `gold-eval-org`
- **Principal:** `gold-eval-reader` (capabilities: `query:execute`, `document:read_state`, `index:rebuild`; per `src/api/reindex.py`, the job creator is allowed to `GET /api/v1/reindex-jobs/{job_id}` on their **own** job even without `index:read`, so full end-to-end polling works with `gold-eval-reader`).

| ID | Steps in Obsidian Desktop | Expected Result | What to Record |
|---|---|---|---|
| **F01, F04** | Open the OpsBrain Sidebar. Open a valid, approved, indexed active note (e.g. `order-api-v4-2-0-2026-11-24.md`). | Sidebar displays `document_id`, `document_type`, and the **`Query ready`** badge. Clicking `Details` shows `Retrieval eligible: Yes`, `Index status: ready`, `Query ready: Yes`. | `request_id`, screenshot of `Query ready` badge. |
| **F05** | Switch to a `deprecated` note (e.g. `notification-dispatcher-cb-legacy-runbook.md`). | Sidebar displays the **`Not eligible`** badge. Clicking `Details` shows `Document status: deprecated`, `Retrieval eligible: No`, and `Reasons` containing `document_not_active`. | `document_id`, screenshot of `Not eligible` + `Details`. |
| **F02** | Open (or create a temporary) Markdown note without a `document_id` in frontmatter. | Sidebar displays **`Missing document_id`** warning in the status panel; no `GET /documents/{id}` request is sent. | Screenshot of `Missing document_id` warning. |
| **F03** | Close all open note tabs (no active note). Switch mode to **`Search evidence`**, enter a vault question (e.g. about `order-api`), and click **`Search`**. | Sidebar shows `No active Markdown note` and **`Hybrid · Top 5 · Vault-wide`**. Request omits `active_document_id` and returns `Retrieved evidence` cards. | Footer `request_id`, screenshot of vault-wide results. |
| **F06** | Reopen `order-api-v4-2-0-2026-11-24.md`, keep **`Search evidence`** mode, enter a note-related question, and click **`Search`**. | Label shows `Hybrid · Top 5 · Active context`. Displays **`Retrieved evidence`** cards (with `Show more/less` for long excerpts) and footer `request_id`. | Footer `request_id`. |
| **F07, F08** | Switch to **`Ask OpsBrain`**, enter an answerable question from the vault, and click **`Ask`**. After the answer renders, click a **`[cit_1]`** (or `[cit_2]`) chip. | Displays `Answer` with `[cit_N]` chips and `Sources` cards. Clicking the chip scrolls the Sidebar to the matching source card and highlights it. | Footer `request_id`, screenshot of answer + highlighted card. |
| **F09** | On a source card, click **`Open source ↗`**. | Opens the exact source Markdown file in the main editor pane and jumps to the excerpt line; **the OpsBrain Sidebar remains open**. | Opened file path + line number, screenshot of editor + sidebar. |
| **F10** | With results from F07 visible, switch to another note in `data/gold-vault`. | Previous results and citations **remain visible**; banner **`Showing results for context: <document_id>`** appears. | Screenshot of context banner while viewing another note. |
| **F11** | In **`Ask OpsBrain`** mode, ask a question with no supporting evidence in the vault and click **`Ask`**. | Displays **`Insufficient evidence to answer safely.`** with the abstention reason, `Search evidence` / `Ask again` buttons, and footer `request_id`; no fabricated answer. | Footer `request_id`, `abstention_reason`. |
| **F12, F13, F14, F15 (`gold-eval-reader`)** | Open `order-api-v4-2-0-2026-11-24.md` -> click **`Reindex`** -> select `chunks` -> enter a reason -> click **`Submit`**. Run `python -m scripts.run_reindex_workers` in a backend terminal and watch the Sidebar every ~3s. | `POST /api/v1/reindex-jobs` returns `202 Accepted` with `job_id`. Because `gold-eval-reader` created the job, `GET` polling returns `200` and transitions **`queued` -> `running` -> `completed`** (showing `1 skipped (of 1)` if already current, and auto-refreshing `Query ready`). | `job_id`, `request_id`, screenshot of `completed` state. |

---

## 3. Demo B — ACL Fixtures (`acl-eval-ft-org`, vault `tests/fixtures`)

- **Obsidian Desktop Vault:** `tests/fixtures` (or a local ACL vault containing `restricted-allowed.md`, `restricted-blocked.md`, `v3-restricted-client-key.md`; set `Vault name override` in Settings if needed to match `source_uri`).
- **Organization:** `acl-eval-ft-org`
- **Principals** (load tokens from git-ignored `data/local/acl_eval_tokens.json`, never record tokens externally):
  - `acl-cap-reader`: `query:execute`, `document:read_state` (role `incident-reader`)
  - `acl-cap-operator`: `query:execute`, `document:read_state`, `index:rebuild`, `index:read` (role `incident-reader`)
  - `acl-incident-reader-revoked`: `query:execute` (membership revoked)

| Scenario | Principal | Steps in Obsidian Desktop | Expected Result | What to Record |
|---|---|---|---|---|
| **ACL Allowed** | `acl-cap-reader` | Open `restricted-allowed.md` -> run `Ask OpsBrain` or `Search evidence` on content permitted for `incident-reader`. | Returns `200` (`answered` or `evidence_returned`) with valid citations to `restricted-allowed`. | Footer `request_id`. |
| **ACL Blocked (Query & Status)** | `acl-cap-reader` | Query about content from `restricted-blocked.md` (outside `incident-reader` access) in both `Search evidence` and `Ask OpsBrain`. If opening the blocked note, check the status panel. | - In `Search evidence` (`evidence_only`): if other authorized documents exist (`restricted-allowed`, `v3-restricted-client-key`), HTTP `200` (`abstained=false`) is valid as long as **`restricted-blocked` is completely absent**.<br>- In `Ask OpsBrain` (`answer`) when authorized evidence does not support the answer, or when zero authorized evidence remains: returns **`abstained`** (`Insufficient evidence to answer safely.`).<br>- Using `restricted-blocked` as `active_document_id` or checking its status returns generic **`404`** (`Status unavailable (404)`), revealing neither existence nor content. | Footer `request_id`, confirm `restricted-blocked` is absent from all surfaces. |
| **E03 (Reindex 403)** | `acl-cap-reader` | On `restricted-allowed.md`, click **`Reindex`** -> enter a reason -> click **`Submit`**. | Displays **`Reindex failed`** with **`Permission denied: your token lacks index:rebuild capability.`** (HTTP `403`) and **no** `Safe retry` button. | `request_id` in error details, screenshot of `403` error. |
| **Token Switch & Session Cache** | `acl-cap-reader` -> `acl-cap-operator` | Open **Settings -> OpsBrain** and replace `API Bearer token` from `acl-cap-reader` to **`acl-cap-operator`**. Return to the OpsBrain Sidebar. | All previous `questionText`, query/citation results, `Reindex` state, and document status from `acl-cap-reader` are **completely cleared**; Sidebar reloads status using the new token. | Screenshot of clean Sidebar state after token switch. |
| **F12, F13, F14, F15 (Reindex & Worker)** | `acl-cap-operator` | Open `restricted-allowed.md` -> **`Reindex`** -> select `chunks` -> enter a reason -> **`Submit`**. Run `python -m scripts.run_reindex_workers` in a backend terminal and watch the Sidebar every ~3s. | `POST 202` with `job_id` -> polling updates **`queued` -> `running` -> `completed`**. If already current, displays **`1 skipped (of 1)`** (F15) and auto-refreshes **`Query ready`** (F14). | **`job_id`**, `request_id`, screenshot of `completed` state. |
| **Permission Revocation** | `acl-incident-reader-revoked` | Switch token in Settings to **`acl-incident-reader-revoked`**. Re-run the query against `restricted-allowed.md`. | `Active context` returns `404` (`context_document_not_found`) and `Vault-wide` query returns **`abstained`**, confirming revoked access is enforced. | Footer `request_id`. |

---

## 4. Backend Audit Cross-Check

After completing Demo A and Demo B, recorded `request_id` and `job_id` values can be cross-checked (read-only) against `audit_events` in `opsbrain_test` to confirm `query.executed`, `query.abstained`, and `reindex.*` audit entries match the manual session.
