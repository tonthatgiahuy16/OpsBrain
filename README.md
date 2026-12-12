# OpsBrain

OpsBrain is an evidence-first knowledge system for IT incident investigation. It stores versioned Markdown documents in PostgreSQL and returns citations for evidence the querying principal can read. The API supports evidence-only retrieval and a grounded `answer` mode whose sentences must cite authorized evidence; both modes abstain when retrieval yields no eligible evidence.

**Stack:** Python 3.11 | FastAPI | PostgreSQL + pgvector (RLS) | SQLAlchemy | Alembic | Ollama | Docker Compose

## Current status

- **Merged baseline:** M7 closed in PR #54 at `3db05cb` on 2026-12-09. It includes provenance-bound document relationships, bounded ACL and lifecycle-aware graph traversal, `hybrid_graph` query evidence, and singleton `["relationships"]` reindex. [Recorded M7 verification](docs/project/CURRENT_STATUS.md) includes a Huy-reported full suite of `302 passed` across two test databases and a migration downgrade/upgrade check.
- **M8 evaluation candidate:** `data/gold-vault/`, `gold_questions_v2.jsonl`, the corpus loader, evaluator changes, and [the current M8 rerun](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md) extend the evaluation. The report records 65 synthetic questions against a 107-document corpus and compares vector, hybrid, and hybrid plus graph at `top_k=5` with stable graph traversal ordering. Its recorded code reference is `3db05cb+dirty`; the manifest pins the exact source files by hash. Full-suite verification on two isolated test databases was `313 passed, 0 skipped`. M8 closure is tracked in [project status](docs/project/CURRENT_STATUS.md).
- **Evaluation scope:** [M7 results](docs/evaluation/runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md) show a multi-hop gain on the smaller corpus. The [current M8 rerun](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md) records lower overall Document Recall@5 for hybrid plus graph than for vector (`0.772` versus `0.823`) and no detected ACL leakage in its measured cases and response surfaces. Earlier M8 captures were archived outside the repository.
- **Live local E2E (M5):** separate author and reviewer principals completed ingestion, cross-principal job reads, document state, independent approval, vector query, and reindex flows. The reviewer had all seven baseline capabilities.

This is a local prototype, not a production incident-management platform.

## What is implemented

- Validated Markdown ingestion with immutable document versions, lifecycle state, audit events, and idempotency.
- Queued ingestion and reindex jobs with worker attempts, lease fencing, and stale-worker reclaim.
- Organization isolation, user/team/role ACL resolution, capability enforcement, and PostgreSQL RLS for protected records.
- ACL-filtered vector, PostgreSQL `english` full-text (`tsvector`/GIN), and hybrid RRF (`k=60`) retrieval with evidence citations and retrieval-gate abstention.
- Explicit frontmatter relationship extraction, bounded `hybrid_graph` expansion, per-hop ACL and temporal checks, and reauthorization before graph evidence is returned.
- Reindex support for singleton `["relationships"]`; derived sets activate only after their configured components are complete.
- Document state, review, ingestion, query, and reindex HTTP endpoints.
- Recorded vector-only, ACL-sensitive, `v1.2` vector/hybrid, `v1.3` vector/hybrid/graph, and `v2` evaluation artifacts.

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
- Keep local opaque query tokens outside Git. The M8 corpus loader writes its evaluation token files under the system temporary directory by default.

## Current limitations

- `response_mode: answer` runs one local Ollama planner call to assess support for each question part, followed by generation when all parts are supported. The planner narrows evidence; backend validation requires technical identifiers and numbers from answer anchors and rejects unsupported citations. CPU-only models can take tens of seconds per stage; treat answers as grounded drafts, not verified facts.
- Citation and identifier checks do not prove that every claim is fully entailed by its excerpt or that conceptual parts were answered. M8 and holdout v1/v2 have been inspected while improving this path, so a fresh unseen holdout is required for an independent answer-quality claim about the new planner.
- The current M8 rerun records that all three strategies returned evidence and did not abstain for any of the 19 scored questions that require abstention. Abstention accuracy is `43/62`, with three mixed public/restricted ACL questions excluded from that metric. See the [M8 case analysis](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md).
- The sample corpus and evaluation data are synthetic. Results apply only to the recorded corpus, access context, model, and configuration.
- Production deployment, external-effect recovery, worker heartbeat, backup/restore, and the Obsidian plugin remain future work.

## Documentation

- [Project specification](docs/project-specification.md)
- [Minimal API contract](docs/contracts/minimal-api.md)
- [Document frontmatter contract](docs/contracts/document-frontmatter.md)
- [Storage schema contract](docs/contracts/storage-schema.md)
- [Current project status](docs/project/CURRENT_STATUS.md)
- [Execution plan](docs/project/EXECUTION_PLAN.md)
- [Evaluation datasets and reports](docs/evaluation/README.md)
- [Script order and purpose](scripts/README.md)
- [Synthetic vaults](data/README.md)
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
| `data/gold-vault/` | Synthetic M8 evaluation corpus |
| `tests/` | Unit, API, database, and concurrency coverage |

## Repository safety

Do not commit `.env`, opaque tokens, private vaults, raw operational logs, model caches, or database volumes.
