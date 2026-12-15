# OpsBrain

OpsBrain helps engineers investigate IT incidents from versioned Markdown notes. In Obsidian Desktop, open a deployment note, search for related evidence, then ask a question and follow a citation back to the source passage. When no eligible evidence remains, OpsBrain abstains.

PostgreSQL stores the authoritative document versions and permissions. FastAPI filters access before retrieval and checks the selected evidence again before returning an answer. The TypeScript plugin calls FastAPI only. The backend uses local Ollama models for embeddings and answer generation.

**Stack** | Python 3.11 | FastAPI | SQLAlchemy | Alembic | PostgreSQL with pgvector | Ollama | Docker Compose | TypeScript

## Current status

OpsBrain is a local prototype. The [Obsidian Desktop plugin](obsidian-plugin/) supports active-note and vault-wide queries, source navigation, document status and single-document reindexing. [Build the plugin](#obsidian-desktop) or [start the API](#quick-start).

| Evaluation | What the recorded run shows |
| --- | --- |
| [Obsidian integration, 2026-12-15](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md) | The desktop demos covered citations, abstention, reindexing and switching users. The automated access control list (ACL) matrix passed 36 cases with no detected leaks. One graph case was skipped because the fixture organization had no relationship extractor. All 20 requests expected to produce audit events matched the expected event type, outcome and actor. |
| [Answer quality, 2026-12-14](docs/evaluation/runs/ANSWER_MODE_M8_CLOSURE_2026-12-14.md) | On an eight-question holdout, hybrid answer mode abstained on all four unanswerable questions and on two of the four answerable questions. |
| [Retrieval, 2026-12-10](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md) | On 65 synthetic questions over 107 documents, vector search had higher overall Document Recall@5 than hybrid search with graph expansion (0.823 vs. 0.772). |

The next milestone focuses on operational reliability, backup and restore, and a reproducible release.

## What is implemented

- Validated Markdown ingestion with immutable document versions, lifecycle state, audit events, and idempotency.
- Queued ingestion and reindex jobs with worker attempts, lease fencing, and stale-worker reclaim.
- Organization isolation, user/team/role ACL resolution, capability enforcement, and PostgreSQL row-level security (RLS) for protected records.
- ACL filtering for vector, PostgreSQL `english` full-text (`tsvector`/GIN), and hybrid reciprocal rank fusion (`k=60`) retrieval with evidence citations and retrieval-gate abstention.
- Explicit frontmatter relationship extraction, bounded `hybrid_graph` expansion, per-hop ACL and temporal checks, and reauthorization before graph evidence is returned.
- Reindex support for singleton `["relationships"]`; derived sets activate only after their configured components are complete.
- Document state, review, ingestion, query, and reindex HTTP endpoints.
- Local answer planning, citation validation and controlled abstention when evidence cannot support the requested answer.

## Quick start

### Prerequisites

- Docker Desktop or Docker Engine with Compose
- Python 3.11
- PowerShell on Windows
- For queries, local Ollama with `nomic-embed-text` for embeddings and `qwen2.5:7b` for answer mode, using the [default settings](.env.example)

Run the commands below from the repository root. The quick start brings up the API and checks database connectivity. To query documents, you also need indexed notes and a token for a principal authorized to read them.

### Configure and start services

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Edit .env to replace the example database passwords before running beyond local dev.
docker compose up -d --build --wait db
docker compose up -d --build api
docker compose ps
```

With the default ports, the API listens at `http://localhost:8000` and interactive documentation is available at [Swagger UI](http://localhost:8000/docs).

### Prepare Python and migrate the database

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Keep `db:5432` in the container API connection string. For host-side migrations and workers, set `MIGRATION_DATABASE_URL` and `WORKER_DATABASE_URL` to use `127.0.0.1` and the published `POSTGRES_PORT` (default `5432`). Shell values override `.env`. Clear stale overrides before migrating.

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

A `healthy` response confirms PostgreSQL connectivity and pgvector availability. Document ingestion and model inference require separate checks.

## Obsidian Desktop

Use a vault whose notes correspond to indexed documents in the API's database. For a synthetic demo, follow the [corpus and worker setup](scripts/README.md) and the [desktop checklist](docs/evaluation/OBSIDIAN_M9_MANUAL_CHECKLIST.md). The recorded demo used a separate `opsbrain_test` database on port `5433`. Keep the API, loader and workers on the same database and configure the API's `LOCAL_QUERY_TOKEN_MAP_JSON` for the demo principals.

Build with Node.js 24 and npm. The plugin tests use Node's built-in test runner with TypeScript files.

```powershell
npm --prefix obsidian-plugin ci
npm --prefix obsidian-plugin test
npm --prefix obsidian-plugin run build
```

1. Copy `main.js`, `manifest.json` and `styles.css` from `obsidian-plugin/` into `<vault>/.obsidian/plugins/opsbrain/`. Reload Obsidian and enable **OpsBrain** under **Community plugins**.
2. In **Settings > OpsBrain**, set **API base URL** and enter the session-only Bearer token for the vault's organization. Changing the API origin clears the token.
3. Open a note with a `document_id` in its frontmatter and run **OpsBrain: Open sidebar**. Check for **Query ready**, then use **Search evidence** or **Ask OpsBrain**. Select a citation and choose **Open source** to inspect the passage.
4. To reindex the active document, use a principal with `index:rebuild`, choose one target and enter a reason. Run `python -m scripts.run_reindex_workers` in the configured Python environment to process queued work. A completed job can show `skipped` when the index is already current.

See the [integration matrix](docs/evaluation/OBSIDIAN_INTEGRATION_MATRIX.md) for expected behavior when access is denied or a session changes.

## Backend tests

The commands below run pytest in a disposable API container against two dedicated databases. Compose resolves the hostname `db` inside the container.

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
$testDatabaseSql | docker compose exec -T db sh -lc 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1'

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

The test databases persist in the local Docker volume and can be reused on later runs. The [hosted CI workflow](.github/workflows/ci.yml) follows the same two-database model.

## Runtime boundaries

- API requests use the least-privilege `opsbrain_app` role and transaction-local identity context.
- Background workers use the separate `opsbrain_worker` role because they process queued work across organizations.
- Capability grants and revocations use `scripts/manage_capability.py` with the owner connection; every actual transition writes an audit event.
- Keep local opaque query tokens outside Git. The M8 corpus loader writes its evaluation token files under the system temporary directory by default.

## Current limitations

- Answer generation can take tens of seconds per stage on CPU. Citation and identifier checks cannot prove that a passage supports every claim. Review the linked excerpts before acting on an answer.
- Retrieval can return related material that does not answer the question. In the [M8 retrieval benchmark](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md), all three strategies returned evidence on all 19 scored questions requiring abstention. The later answer-mode evaluation above measures a separate decision about whether the evidence supports an answer.
- Results are specific to the synthetic corpus, permissions, models and configurations in each report. The [earlier graph evaluation](docs/evaluation/runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md) showed a multi-hop gain on a smaller corpus.
- The plugin is desktop-only. Local prototype auth uses static token maps over loopback HTTP; production deployment, OIDC/TLS, worker heartbeats and external side-effect recovery remain future work. Backup/restore scripts and a local restore drill are documented in [the M10 release report](docs/evaluation/runs/OPS_BRAIN_M10_RELEASE_REPORT_2026-12-15.md).

## Documentation

- [Project specification](docs/project-specification.md)
- [Minimal API contract](docs/contracts/minimal-api.md)
- [Document frontmatter contract](docs/contracts/document-frontmatter.md)
- [Storage schema contract](docs/contracts/storage-schema.md)
- [System architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [M10 reliability & release report](docs/evaluation/runs/OPS_BRAIN_M10_RELEASE_REPORT_2026-12-15.md)
- [Obsidian integration results](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md)
- [Evaluation datasets and reports](docs/evaluation/README.md)
- [Script order and purpose](scripts/README.md)
- [Synthetic vaults](data/README.md)
- [Audit trail](AUDIT.md)

## Repository map

| Path | Purpose |
| --- | --- |
| `obsidian-plugin/` | Obsidian Desktop sidebar, API client and plugin tests |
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
