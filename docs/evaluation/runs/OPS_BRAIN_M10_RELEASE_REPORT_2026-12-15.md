# OpsBrain M10 — Reliability & Portfolio Release Report

- **Date:** 2026-12-15
- **Scope:** Security hygiene (`H1`–`H3`, `M1`), structured logging, readiness probes, request/concurrency limits (`M2`), CI expansion (`M3`), backup/restore tooling (`M4`), and portfolio architecture documentation.

## 1. Implemented Changes

| Area | Finding / Requirement | Implementation | Verification |
| --- | --- | --- | --- |
| Logging & Error Sanitization | `H1`: `logger.exception` & SQL echo risk | Replaced raw traceback logging in `src/api/errors.py` with structured `error` log (`request_id`, `exception_type`, `error_code`); added `src/logging_utils.py` (`JsonFormatter` + `SensitiveDataFilter` redacting DSNs, `Bearer` tokens, `password=`); set `SQLALCHEMY_ECHO=False` default in `src/config.py` & `src/database.py` | Automated (`tests/test_m10_reliability.py`) |
| Network & Compose Hygiene | `H2`: Unbound Compose ports & default passwords | Bound `db` and `api` ports in `docker-compose.yml` to `127.0.0.1` by default (`POSTGRES_BIND_HOST`, `API_BIND_HOST`) and required `.env` variables via `:?` instead of hardcoded compose passwords | YAML & diff inspected; live `docker compose up` `unverified` (Docker daemon offline) |
| Least-Privilege Role Isolation | `H3`: API received `WORKER_DATABASE_URL` | Removed `WORKER_DATABASE_URL` from `api` service in `docker-compose.yml`; converted `worker_engine` in `src/database.py` to lazy initialization (`get_worker_engine()`); API never opens a `BYPASSRLS` connection | Automated (`tests/test_m10_reliability.py`) |
| Evaluation Token Hygiene | `M1`: Hardcoded tokens in `load_gold_vault.py` | Replaced 12 hardcoded tokens in `scripts/load_gold_vault.py` with `secrets.token_urlsafe(32)` + `--rotate-tokens` persisted in local `tokens.json` | Automated (`tests/test_m10_reliability.py`, `tests/test_load_gold_vault.py`) |
| Reliability & Limits | `M2`: Request size, Ollama concurrency & retries | Added outer ASGI `_RequestSizeLimitMiddleware` (`413 request_too_large` for both `Content-Length` and chunked/unbounded streams > `1 MB`, with `normalize_request_id()` sanitizing `X-Request-Id`), structured JSON access logs, `GET /health/readiness` (DB + Ollama), `ollama_inference_slot()` (`src/retrieval/ollama_guard.py`), and bounded embed retries (`src/ingestion/ollama_embeddings.py`) | Automated (`tests/test_m10_reliability.py`, `tests/test_health.py`, `tests/test_query_api.py`) |
| Backup & Restore | `M4`: Safe dump/restore + RLS verification | Added `scripts/backup_opsbrain.py` (custom dump under `data/local/backups/`, passing `PGPASSWORD` via env rather than `docker exec` argv) and `scripts/restore_opsbrain.py` (validates DB name `^[a-z][a-z0-9_]{0,62}$`, refuses existing DBs, strips PG17+ `transaction_timeout` on PG16, restores privileges, hard-fails via `assert_verification_passed()` if RLS or restricted isolation fails) | Unit tests passed; Huy-executed live drill on `opsbrain_test` -> `opsbrain_restore_drill_v2` verified `counts={'organizations': 5, 'documents': 123, 'document_versions': 258, 'derived_sets': 121, 'chunks': 385, 'audit_events': 3104}`, all 4 RLS flags `True`, `restricted_without_ctx=0` |
| CI & Architecture Docs | `M3` & Portfolio Gate | Added `obsidian-plugin` (`ci`, `test`, `build`, direct-connection grep) and `pip check` to `.github/workflows/ci.yml`; added `docs/architecture/SYSTEM_ARCHITECTURE.md` | Local `npm run build` & `npm test` passed; GitHub Actions run pending push |

## 2. Verification Results (Observed in Session)

- `pytest tests/test_m10_reliability.py tests/test_health.py tests/test_load_gold_vault.py tests/test_answer_plan.py tests/test_generation.py -q`: **`129 passed in 2.78s`** (isolated unit/API tests after the final security fixes).
- `pytest tests/test_query_api.py tests/test_reindex_api.py tests/test_rls_acl_enforcement.py tests/test_m10_reliability.py -q`: **`35 passed, 1 skipped in 21.89s`** (`opsbrain_test`; 1 concurrency test skipped because `OPSBRAIN_CONCURRENCY_DATABASE_URL` was not set locally).
- `npm --prefix obsidian-plugin run build`: exit `0` (`tsc -noEmit -skipLibCheck && node esbuild.config.mjs production`).
- `npm --prefix obsidian-plugin test`: **`62 passed, 0 failed`**.
- Live backup/restore drill (Huy-executed after hardening existing-DB refusal and `assert_verification_passed`):
  - `backup_opsbrain.py`: `opsbrain_test_drill.dump` (`2,717,396 bytes`, `sha256=c73aadc13e423589345b82123897a57dfc5b2f6c6bbb1a84535372b29f7e6481`).
  - Negative test (`--target-db opsbrain_test`): refused with `ValueError: Refusing to overwrite existing database 'opsbrain_test'`.
  - Safe restore (`--target-db opsbrain_restore_drill_v2 --drop-after-verify`): `restore_verified` (`organizations=5`, `documents=123`, `document_versions=258`, `derived_sets=121`, `chunks=385`, `audit_events=3104`; `rls={'audit_events': True, 'chunks': True, 'document_versions': True, 'documents': True}`; `restricted_without_ctx=0`).
- `git diff --check`: exit `0` (clean).

## 3. Limitations & Remaining Manual Steps

1. **Docker Compose Clean-Start & Full CI:** `docker-compose.yml` syntax and `.github/workflows/ci.yml` updates are pending live `docker compose up` and GitHub Actions execution after push.
2. **Portfolio Video Demo:** Walkthrough recording of Obsidian Desktop + FastAPI + Worker remains a manual step for Huy.
