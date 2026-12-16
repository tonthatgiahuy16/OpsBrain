# Clean-Start Verification Run (2026-12-16)

- **Commit:** `6a1b1ca` (`main`, before uncommitted documentation/clean-start edits)
- **Host OS:** Windows (PowerShell)
- **Configuration:** `.env` initialized from `.env.example` with `POSTGRES_PORT=5433` (port `5432` could not bind on this Windows host; `MIGRATION_DATABASE_URL` and `WORKER_DATABASE_URL` updated to `127.0.0.1:5433/opsbrain`, `DATABASE_URL` kept on `db:5432/opsbrain`).
- **Pre-fix found & resolved during clean-start:** `migrations/init_roles.sh` had `CRLF` in the working tree on Windows, causing `postgres` container init to fail with `/usr/bin/env: 'bash\r': No such file or directory`. Converted working tree `migrations/init_roles.sh` to `LF` (matching `HEAD`) and added `.gitattributes` (`*.sh text eol=lf`) so future Windows checkouts preserve `LF`.

## Executed Steps & Observed Results

1. **Clean PostgreSQL volume & startup:**
   - `docker compose down -v`
   - `docker compose up -d --build --wait db` → `opsbrain-postgres` healthy.
2. **Alembic migrations (`.venv` Python 3.11):**
   - `python -m alembic upgrade head` → upgraded to `a7e8f9a0b1c2 (head)`.
   - `python -m alembic current` → `a7e8f9a0b1c2 (head)`.
   - `python -m alembic check` → `No new upgrade operations detected.`
3. **API container & readiness:**
   - `docker compose up -d --build api` (with stale shell `DATABASE_URL` cleared).
   - `GET /health` → `status: healthy` (`database.connected: true`, `pgvector_ready: true`).
   - `GET /health/readiness` → `status: ready` (`database.connected: true`, `ollama.reachable: true`).
4. **Gold vault ingestion, indexing & `AH2-001` API query:**
   - `python -m scripts.load_gold_vault --token-dir $tokenDir` → `organization=gold-eval-org documents=107 reindex_jobs=99`.
   - `python -m scripts.run_reindex_workers` → `chunks=99 embeddings=99 full_text=99 relationships=99` (duration `3m28s`).
   - API recreated with `LOCAL_QUERY_TOKEN_MAP_JSON` from `$tokenDir\token_map.json`; `/health/readiness` → `ready`.
   - `POST /api/v1/queries` (`AH2-001`, `hybrid`, `answer` mode, `qwen2.5:7b`) → `status: answered`, `abstained: false`, `evidence_count: 5` (duration `2m39s`).
   - Obsidian Desktop UI steps were **not** re-run in this clean-start; UI behavior remains covered by the earlier M9 walkthrough and automated plugin tests below.
5. **Obsidian plugin checks:**
   - `npm --prefix obsidian-plugin test` → `62 passed, 0 failed`.
   - `npm --prefix obsidian-plugin run build` → succeeded.

## Redacted Output Excerpt

```text
# load_gold_vault + run_reindex_workers (tokens written to temp dir, not printed)
organization=gold-eval-org documents=107 reindex_jobs=99 tokens_dir=<TEMP>\opsbrain-gold-eval
chunks=99 embeddings=99 full_text=99 relationships=99

# POST /api/v1/queries (AH2-001, Bearer <REDACTED>)
{
    "status":  "answered",
    "response_mode":  "answer",
    "abstained":  false,
    "answer":  "The rate-limit configuration keys `RATE_LIMIT_BURST_CAPACITY` and `RATE_LIMIT_REFILL_PER_SEC` were added in auth-gateway v3.3.0-rc1. [cit_2] The Redis session prefix used for fallback reads was `v1:sess:`. [cit_2]",
    "evidence_count":  5
}
```
