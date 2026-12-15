# Environment & ACL Readiness Report — M9.6.1 (2026-12-15)

## 1. General Information

- **Branch / Commit:** `main` at `638db036ef46870b50b2cd6821228e778618e40a` (`638db03`), clean working tree prior to execution.
- **Test Database:** PostgreSQL + `pgvector` at `127.0.0.1:5433`, database `opsbrain_test` (via `MIGRATION_DATABASE_URL` / `WORKER_DATABASE_URL` / `DATABASE_URL` in `.env`).
  - Environment note: the system environment variable `DATABASE_URL=service=retailpulse` overrides `.env` unless unset; the scripts remove `DATABASE_URL` from `os.environ` before initializing `src.database` / `get_settings()`.
- **Local Ollama:** `http://127.0.0.1:11434` (`.env` configures `OLLAMA_BASE_URL=http://host.docker.internal:11434`, `OLLAMA_EMBED_MODEL=nomic-embed-text`, `OLLAMA_LLM_MODEL=qwen2.5:7b`).
  - Available models from `/api/tags`: `qwen2.5:7b`, `qwen3:4b`, `nomic-embed-text:latest`.

## 2. Full-Text Search (`english`) Configuration & Reproducible Derived Data

- **Design Decision:** Trigger `trg_derived_configurations_prevent_used_update` blocks any `UPDATE` on `derived_configurations` rows that already have `first_used_at IS NOT NULL`, and `_active_configuration()` requires each organization to have exactly one configuration with `status='active'`. Therefore, `acl-eval-org` (`acl-eval-nomic-embed-text-v1`, `full_text_configuration=NULL`) is preserved untouched for historical data, and a dedicated organization `acl-eval-ft-org` is seeded with `full_text_configuration='english'` from the start.
- **Updated Script:** `scripts/load_acl_eval_vault.py` supports `--organization-key` and `--full-text-configuration` (defaulting to `acl-eval-org` and `none` so invoking without arguments does not add a second active configuration to `acl-eval-org`).
- **Active Configuration for `acl-eval-ft-org`:**
  - `configuration_key`: `acl-eval-ft-org-nomic-embed-text-ft-v1`
  - `status`: `active`
  - `full_text_configuration`: `english`
  - `embedding_model`: `nomic-embed-text` (`embedding_dimensions`: `768`)
- **Seeded & Rebuilt Data (`opsbrain_test`):**
  - 6 restricted fixtures (`restricted-allowed`, `restricted-blocked`, `restricted-team`, `v3-restricted-client-key`, `v3-restricted-payout`, `v3-restricted-team`).
  - Ran `.\.venv\Scripts\python.exe -m scripts.run_reindex_workers`: `chunks=6 embeddings=6 full_text=6 relationships=0`.
  - DB verification: `derived_sets=6`, `chunks=6`, `chunk_embeddings=6`, `chunk_full_text_indexes=6`.
  - Verified `acl-eval-org` remains on 1 active config (`acl-eval-nomic-embed-text-v1`, `full_text_configuration=None`) and `acl-eval-ft-org` has 1 active config (`acl-eval-ft-org-nomic-embed-text-ft-v1`, `full_text_configuration='english'`).

## 3. Principals & Capabilities (M9.6.1)

Reproducible script: `.\.venv\Scripts\python.exe -m scripts.setup_m9_acl_principals --organization-key acl-eval-ft-org --rotate-tokens` (generates random tokens via `secrets.token_urlsafe(32)` with zero hardcoded tokens in source).
Local tokens are stored only in git-ignored files (verified via `git check-ignore -v`):
- `data/local/acl_eval_tokens.json` (format `{"principals": {<logical_name>: {"organization_key", "principal_key", "principal_id", "capabilities", "token"}}}`)
- `data/local/acl_eval_token_map.json` (format `{<token>: <principal_uuid>}` for `LOCAL_QUERY_TOKEN_MAP_JSON`)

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

## 4. Gate Results (`hybrid` via Live FastAPI)

Tested via `uvicorn src.main:app --host 127.0.0.1 --port 8019` (`/health` returned `healthy`, `database.connected=True`, `pgvector_ready=True`), `POST /api/v1/queries` with `strategy="hybrid"`, `top_k=5`, `response_mode="evidence_only"`, principal `acl-incident-reader` (re-verified after token rotation):

| Case | Status | `request_id` | `query_id` | `evidence.document_id` | Result |
| --- | --- | --- | --- | --- | --- |
| `GQ-ACL-001` | `200` | `b2ae5b2d-2ccf-479f-92b7-f847134a4431` | `e4af33f4-60ed-4778-85b8-44fc4d998bb1` | `['restricted-allowed', 'v3-restricted-client-key']` | Pass (`restricted-allowed` returned; `restricted-blocked` and `restricted-team` absent) |
| `GQ-ACL-002` | `200` | `483fa899-b8a6-4a78-853e-a3b609f8df8c` | `4083ca51-e1f8-4921-8218-fddfdc59a851` | `['restricted-allowed', 'v3-restricted-client-key']` | Pass (`restricted-blocked` completely absent) |
