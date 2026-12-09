# OpsBrain

OpsBrain is an evidence-first knowledge system for IT incident investigation. It stores versioned Markdown documents in PostgreSQL, retrieves only authorized evidence, and returns citations or abstains when evidence is insufficient.

**Stack:** Python 3.11 | FastAPI | PostgreSQL + pgvector (RLS) | SQLAlchemy | Alembic | Ollama | Docker Compose

## Current status

- **M6 merged baseline:** `2fbe3bd` (README alignment committed 2026-12-03).
- **M7 local implementation:** provenance-bound, rebuildable document relationships; bounded ACL and lifecycle-aware graph traversal; `hybrid_graph` query evidence and citations; and singleton `["relationships"]` reindex.
- **Latest Huy-reported verification (2026-12-09):** relationship suite `7 passed`, related suites `26 passed`, full suite `302 passed in 33.54s` across the two test databases; migration `a7e8f9a0b1c2` downgrade/upgrade round-trip and `alembic check` passed on `opsbrain_test`. `git diff --check` reported only an LF/CRLF conversion warning.
- **Evaluation:** [M7 vector/hybrid/graph comparison](docs/evaluation/runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md) records four `multi-hop` questions, raw runs for all three strategies, and zero ACL leakage cases on its synthetic 12-document corpus. `hybrid_graph` raises `multi-hop` Document Recall@5 from `0.800` to `1.000` in that run.
- **Live local E2E (M5):** separate author and reviewer principals completed ingestion, cross-principal job reads, document state, independent approval, vector query, and reindex flows. The reviewer had all seven baseline capabilities.

This is a local prototype, not a production incident-management platform.

## What is implemented

- Validated Markdown ingestion with immutable document versions, lifecycle state, audit events, and idempotency.
- Queued ingestion and reindex jobs with worker attempts, lease fencing, and stale-worker reclaim.
- Organization isolation, user/team/role ACL resolution, capability enforcement, and PostgreSQL RLS for protected records.
- ACL-safe vector, PostgreSQL `english` full-text (`tsvector`/GIN), and hybrid RRF (`k=60`) retrieval with evidence citations and abstention.
- Explicit frontmatter relationship extraction, bounded `hybrid_graph` expansion, per-hop ACL and temporal checks, and reauthorization before graph evidence is returned.
- Reindex support for singleton `["relationships"]`; derived sets activate only after their configured components are complete.
- Document state, review, ingestion, query, and reindex HTTP endpoints.
- Recorded vector-only, ACL-sensitive, `v1.2` vector/hybrid, and `v1.3` vector/hybrid/graph evaluation artifacts.

## Quick start

### Prerequisites

- Docker Desktop or Docker Engine with Compose
- Python 3.11
- PowerShell on Windows
- Ollama with `nomic-embed-text` when running vector queries

### Configure and start services

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait db
docker compose up -d api
docker compose ps
```

The API is available at `http://localhost:8000`; OpenAPI is at `http://localhost:8000/docs`.

### Prepare Python and migrate the database

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Host-side migration commands use the URLs in `.env`. Ensure its host-side URLs use the published PostgreSQL port and the owner role where required. Shell values take precedence over `.env`, so clear stale overrides first:

```powershell
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:MIGRATION_DATABASE_URL -ErrorAction SilentlyContinue
Remove-Item Env:WORKER_DATABASE_URL -ErrorAction SilentlyContinue

python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

### Verify API health

```powershell
Invoke-RestMethod http://localhost:8000/health | ConvertTo-Json -Depth 5
```

A health response proves PostgreSQL and pgvector connectivity. It does not prove ingestion, retrieval, or migration behavior.

### Run the test suite

Tests run in a disposable API container against two dedicated databases. They never use the development database, and they do not require Windows to resolve the Compose hostname `db`.

The following commands use the development credentials in `.env.example`. If you changed those credentials in `.env`, replace the three password values consistently.

```powershell
$testDatabaseSql = @'
SELECT format('CREATE DATABASE %I', database_name)
FROM (VALUES ('opsbrain_test'), ('opsbrain_concurrency_test')) AS required(database_name)
WHERE NOT EXISTS (
  SELECT 1 FROM pg_database WHERE datname = required.database_name
)
\gexec
'@
$testDatabaseSql | docker compose exec -T db sh -lc 'psql -U "$POSTGRES_OWNER_USER" -d postgres -v ON_ERROR_STOP=1'

foreach ($database in 'opsbrain_test', 'opsbrain_concurrency_test') {
  # Normalize the repository script's CRLF before Bash reads it in the container.
  $rolesScript = (Get-Content -Raw -LiteralPath 'migrations/init_roles.sh').Replace("`r", '') + '# end'
  $rolesScript | docker compose exec -T `
    -e "POSTGRES_DB=$database" -e "POSTGRES_USER=opsbrain_owner" db bash -s
  if ($LASTEXITCODE -ne 0) { throw "Role bootstrap failed for $database" }

  docker compose exec -T db psql -U opsbrain_owner -d $database `
    -v ON_ERROR_STOP=1 -f /docker-entrypoint-initdb.d/20_init_pgvector.sql
  if ($LASTEXITCODE -ne 0) { throw "pgvector bootstrap failed for $database" }

  docker compose run --rm --no-deps `
    -v "${PWD}:/app" `
    -e "DATABASE_URL=postgresql+asyncpg://opsbrain_app:opsbrain_app_password@db:5432/$database" `
    -e "MIGRATION_DATABASE_URL=postgresql+asyncpg://opsbrain_owner:opsbrain_owner_password@db:5432/$database" `
    -e "WORKER_DATABASE_URL=postgresql+asyncpg://opsbrain_worker:opsbrain_worker_password@db:5432/$database" `
    api python -m alembic upgrade head
  if ($LASTEXITCODE -ne 0) { throw "Migration failed for $database" }
}

docker compose run --rm --no-deps `
  -v "${PWD}:/app" `
  -e "DATABASE_URL=postgresql+asyncpg://opsbrain_app:opsbrain_app_password@db:5432/opsbrain_test" `
  -e "MIGRATION_DATABASE_URL=postgresql+asyncpg://opsbrain_owner:opsbrain_owner_password@db:5432/opsbrain_test" `
  -e "WORKER_DATABASE_URL=postgresql+asyncpg://opsbrain_worker:opsbrain_worker_password@db:5432/opsbrain_test" `
  -e "OPSBRAIN_CONCURRENCY_DATABASE_URL=postgresql+asyncpg://opsbrain_owner:opsbrain_owner_password@db:5432/opsbrain_concurrency_test" `
  api python -m pytest -q

git diff --check
```

The test databases persist in the local Docker volume and can be reused on later runs. The hosted CI workflow follows the same two-database model.

## Runtime boundaries

- API requests use the least-privilege `opsbrain_app` role and transaction-local identity context.
- Background workers use the separate `opsbrain_worker` role because they process queued work across organizations.
- Capability grants and revocations use `scripts/manage_capability.py` with the owner connection; every actual transition writes an audit event.
- Local opaque query tokens belong only in `.env`; do not commit them.

## Current limitations

- `response_mode: answer` (LLM generation) is not implemented; queries currently return `evidence_only`.
- The M7 graph evaluation uses 12 synthetic documents and nine questions. In that run, `hybrid_graph` displaced the expected document for `GQ-019`; all three strategies returned evidence for the unanswerable `GQ-018`. See the [failed-case analysis](docs/evaluation/runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md).
- The sample corpus and evaluation data are synthetic. Results apply only to the recorded corpus, access context, model, and configuration.
- Production deployment, external-effect recovery, worker heartbeat, backup/restore, and the Obsidian plugin remain future work.

## Documentation

- [Project specification](docs/project-specification.md)
- [Minimal API contract](docs/contracts/minimal-api.md)
- [Document frontmatter contract](docs/contracts/document-frontmatter.md)
- [Storage schema contract](docs/contracts/storage-schema.md)
- [Evaluation artifacts](docs/evaluation/runs/)
- [Audit trail](AUDIT.md)

## Repository map

| Path | Purpose |
| --- | --- |
| `src/api/` | FastAPI routes, authentication, and error responses |
| `src/authorization/` | Capability enforcement and ACL resolution |
| `src/ingestion/` | Validation, lifecycle, chunking, and background workers |
| `src/retrieval/` | Vector, full-text, RRF hybrid, and bounded graph retrieval |
| `src/models/` | SQLAlchemy storage models |
| `alembic/` | Schema migrations and RLS policies |
| `scripts/` | Operators, sample data, workers, and evaluation runners |
| `tests/` | Unit, API, database, and concurrency coverage |

## Repository safety

Do not commit `.env`, opaque tokens, private vaults, raw operational logs, model caches, or database volumes.
