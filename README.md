# OpsBrain

**ACL-first incident investigation assistant for versioned Markdown notes, with grounded citations and controlled abstention.**

During an IT incident, the useful evidence may be scattered across deployment notes, alerts, postmortems, and runbooks. Engineers need the current material they are authorized to read, with a way to check the source before acting on an AI-generated answer.

OpsBrain is a local prototype that stores versioned Markdown notes and retrieves authorized evidence for incident investigation. In Obsidian Desktop, an engineer can search, ask a question, and open a citation at its source passage. Answer mode abstains when the selected evidence cannot support the requested answer.

**Built by Ton That Gia Huy** · Python 3.11 · FastAPI · PostgreSQL/pgvector · Ollama · TypeScript · Docker Compose

[Portfolio brief](https://tonthatgiahuy16.github.io/OpsBrain/) · [Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) · [Evaluation reports](docs/evaluation/README.md)

![OpsBrain Obsidian citation and source-jump walkthrough](docs/assets/opsbrain-citation.gif)

*Animated UI walkthrough reproducing the [verified Obsidian Desktop flow](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md) (condensed timing; live local CPU inference takes tens of seconds per stage).*

## Engineering highlights

- Versioned Markdown ingestion with validation, audit events, queued reindexing, and rebuildable derived data.
- User, team, and role access control lists (ACLs), capability checks, and PostgreSQL row-level security (RLS). Query candidates are filtered before ranking and selected evidence is checked again before return.
- Vector, PostgreSQL full-text, and bounded graph retrieval, compared on a synthetic evaluation corpus. The overall M8 result favored vector search over hybrid plus graph at Document Recall@5; see the measured limits below.
- An Obsidian Desktop plugin for queries, citations, document status, and single-document reindexing. The plugin calls FastAPI; it does not connect to PostgreSQL or Ollama.

```mermaid
flowchart LR
    Notes["Markdown incident notes"] --> Ingest["Ingestion API or loader"] --> DB["PostgreSQL versions and permissions"]
    Worker["Reindex worker"] -->|builds derived data in| DB
    Plugin["Obsidian Desktop plugin"] --> API["FastAPI"] --> DB
    API --> Ollama["Local Ollama"]
    API -->|evidence, citations or abstention| Plugin
```

The [system architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) details the access checks, worker roles, and query sequence, and the [Obsidian integration report](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md) describes the recorded desktop checks.

## Current status

The [Obsidian Desktop plugin](obsidian-plugin/) supports active-note and vault-wide queries, source navigation, document status, and single-document reindexing. The table summarizes recorded runs; [the source map](#where-to-inspect-the-implementation) points to the current implementation.

| Evaluation | What the recorded run shows |
| --- | --- |
| [Obsidian integration, 2026-12-15](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md) | The report records desktop walkthroughs covering citations, abstention, reindexing, and switching users. The automated ACL matrix passed 36 executed cases with no detected leaks; one graph case was skipped. All 20 expected audit events matched type, outcome, and actor. |
| [Answer quality, 2026-12-14](docs/evaluation/runs/ANSWER_MODE_M8_CLOSURE_2026-12-14.md) | On an eight-question holdout, hybrid answer mode abstained on all four unanswerable questions **and two answerable questions**. The latter are missed answers, while abstaining on the unanswerable cases avoided unsupported answers in this small run. |
| [Retrieval, 2026-12-10](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md) | On 65 synthetic questions over 107 documents, vector search had higher overall Document Recall@5 than hybrid search with graph expansion (0.823 vs. 0.772). Graph helped some multi-hop cases but lowered overall recall at `top_k=5`; the report does not establish one general cause. |
| [M10 reliability, 2026-12-15](docs/evaluation/runs/OPS_BRAIN_M10_RELEASE_REPORT_2026-12-15.md) | Adds structured logging, request and inference limits, separate API and worker credentials, expanded CI, and backup/restore tooling. A reported local drill restored an isolated test database and checked RLS on four tables. The report records the checks and remaining release limits. |

M10 is merged into `main`. A [clean-start run on 2026-12-16](docs/evaluation/runs/CLEAN_START_2026-12-16.md) verified clean PostgreSQL setup, Alembic migrations, API health/readiness, gold-vault indexing (`107` documents, `99` jobs), an `AH2-001` answered query, and Obsidian plugin tests/build (`62 passed`). These reports still do not establish production readiness.

## How the data flows

1. A Markdown note is validated, reviewed, and stored as a versioned document in PostgreSQL, the system of record.
2. Reindex workers derive chunks, embeddings, full-text rows, and frontmatter relationships from eligible versions. These artifacts can be rebuilt from the documents.
3. For a query, FastAPI authenticates the caller, checks capabilities, and filters document candidates by organization, ACL, lifecycle, and time before ranking.
4. Answer mode uses authorized passages with local Ollama, validates citation references, then rechecks selected evidence before returning an answer or abstaining.
5. The Obsidian plugin displays evidence and opens the cited source note. [Architecture and query sequence](docs/architecture/SYSTEM_ARCHITECTURE.md) show the process and credential boundaries.

## Where to inspect the implementation

| Concern | Source |
| --- | --- |
| Markdown validation, versions, and review | [`src/ingestion/`](src/ingestion/), [`src/api/ingestions.py`](src/api/ingestions.py), [`src/api/reviews.py`](src/api/reviews.py) |
| Job processing, derived indexes, and activation | [`src/ingestion/reindex_worker.py`](src/ingestion/reindex_worker.py), [`src/ingestion/derived_activation.py`](src/ingestion/derived_activation.py) |
| Capabilities, ACL, and RLS | [`src/authorization/`](src/authorization/), [`alembic/`](alembic/) |
| Vector, full-text, fusion, and graph retrieval | [`src/retrieval/`](src/retrieval/) |
| Answer planning, citation checks, and abstention | [`src/retrieval/answer_plan.py`](src/retrieval/answer_plan.py), [`src/retrieval/generation.py`](src/retrieval/generation.py), [`src/api/queries.py`](src/api/queries.py) |
| Readiness, logging, backup, and restore | [`src/main.py`](src/main.py), [`src/logging_utils.py`](src/logging_utils.py), [`scripts/backup_opsbrain.py`](scripts/backup_opsbrain.py), [`scripts/restore_opsbrain.py`](scripts/restore_opsbrain.py) |

## Quick start

### Prerequisites

- Docker Desktop or Docker Engine with Compose
- Python 3.11
- PowerShell on Windows
- Node.js 24 and npm for the Obsidian plugin
- Obsidian Desktop (for the UI workflow)
- For queries, local Ollama with `nomic-embed-text` for embeddings and `qwen2.5:7b` for answer mode, using the [default settings](.env.example)

Run the commands below from the repository root. This section checks API and database readiness. Continue to [Try the core flow](#try-the-core-flow) to index notes and query them.

### Configure and start services

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Replace the example passwords in .env and update all three database URLs to match.
docker compose up -d --build --wait db
```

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
docker compose up -d --build api
docker compose ps
```

After `api` starts, it listens at `http://localhost:8000` with the default ports. Interactive documentation is available at [Swagger UI](http://localhost:8000/docs).

### Verify API health

```powershell
Invoke-RestMethod http://localhost:8000/health | ConvertTo-Json -Depth 5
```

A `healthy` response confirms PostgreSQL connectivity and pgvector availability. Document ingestion and model inference require separate checks.

`/health/readiness` also checks PostgreSQL and whether Ollama responds to `/api/tags`. It returns `503` when either dependency is unavailable. A `ready` response does not confirm that the required models are installed, notes are indexed, or a query succeeds.

## Try the core flow

This path uses the synthetic [gold vault](data/README.md) in the same database as the API. It seeds 107 notes and local demo tokens, then builds the derived indexes. The loader and worker write to the configured database; check `WORKER_DATABASE_URL` before running them. With the default `.env` layout, host-side scripts connect through `127.0.0.1:5432`, while the API container connects to `db:5432`.

<details>
<summary>Load the synthetic gold vault, build indexes, and verify AH2-001 (PowerShell)</summary>

Start Ollama on the host and pull the models named in `.env`:

```powershell
ollama pull nomic-embed-text
ollama pull qwen2.5:7b
```

With the Python environment from Quick start active, load and index the vault. The output reports `documents`, `reindex_jobs`, then processed `chunks`, `embeddings`, `full_text`, and `relationships`. Model inference can take time on CPU.

```powershell
$tokenDir = Join-Path $env:TEMP 'opsbrain-gold-eval'
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11434'
python -m scripts.load_gold_vault --token-dir $tokenDir
python -m scripts.run_reindex_workers
Remove-Item Env:OLLAMA_BASE_URL -ErrorAction SilentlyContinue
```

The loader writes `tokens.json` and `token_map.json` under `$tokenDir`. The API needs that map to identify demo users. Recreate only the API container with the map in the current PowerShell session; keep these files and tokens outside Git.

```powershell
$env:LOCAL_QUERY_TOKEN_MAP_JSON = (Get-Content -Raw (Join-Path $tokenDir 'token_map.json')).Trim()
docker compose up -d --no-deps --force-recreate api
Invoke-RestMethod http://localhost:8000/health/readiness | ConvertTo-Json -Depth 5
```

Build and install the plugin using [Obsidian Desktop](#obsidian-desktop). Open `data/gold-vault` as the Obsidian vault and use the `gold-eval-reader` value from `tokens.json` as the session Bearer token. For one check with a recorded result:

1. Open `order-api-v4-2-0-2026-11-24.md` and confirm that the sidebar shows **Query ready**.
2. Select **Ask OpsBrain** and ask: *Which two rate-limit configuration keys were added in auth-gateway v3.3.0-rc1, and which Redis session prefix was used for fallback reads?*
3. Check that the answer names `RATE_LIMIT_BURST_CAPACITY`, `RATE_LIMIT_REFILL_PER_SEC`, and `v1:sess:`, cites `auth-gateway-v3-3-0-2026-11-19`, and that **Open source** opens that note near **Changes included**. Wording and citation numbers may vary.

This `AH2-001` API query was re-run in the [2026-12-16 clean-start run](docs/evaluation/runs/CLEAN_START_2026-12-16.md); the Obsidian Desktop UI steps above reflect the [recorded M9 desktop walkthrough](docs/evaluation/runs/OBSIDIAN_M9_INTEGRATION_2026-12-15.md) and were not re-run in Obsidian during this clean-start. The [desktop checklist](docs/evaluation/OBSIDIAN_M9_MANUAL_CHECKLIST.md) covers abstention, permissions, and reindex behavior.

</details>

## Obsidian Desktop

Use a vault whose notes correspond to indexed documents in the API's database. The recorded M9 demo used `opsbrain_test` on port `5433`; the quick start above uses the default `opsbrain` database on port `5432`. Keep the API, loader, and workers on the same database. The [script guide](scripts/README.md) explains the loaders, and the [desktop checklist](docs/evaluation/OBSIDIAN_M9_MANUAL_CHECKLIST.md) covers additional UI cases.

<details>
<summary>Build, install, and run the Obsidian plugin</summary>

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

</details>

See the [integration matrix](docs/evaluation/OBSIDIAN_INTEGRATION_MATRIX.md) for expected behavior when access is denied or a session changes.

## Backend tests

The [CI workflow](.github/workflows/ci.yml) runs the Python suite against two dedicated databases and runs the plugin tests and build. For local backend tests, the commands below use a disposable API container; the two test databases persist in the local PostgreSQL volume. Compose resolves the hostname `db` inside the container.

These commands create local test databases and use the example credentials. If you changed the three role passwords in `.env`, update every test connection URL before running them. Use an isolated local development environment.

<details>
<summary>Set up both databases and run the backend suite (PowerShell)</summary>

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
if ($LASTEXITCODE -ne 0) { throw 'Test database creation failed' }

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
if ($LASTEXITCODE -ne 0) { throw 'Backend suite failed' }
```

</details>

The databases can be reused on later runs. Plugin checks are `npm --prefix obsidian-plugin test` and `npm --prefix obsidian-plugin run build` after `npm --prefix obsidian-plugin ci`.

## Runtime boundaries

- API requests use the least-privilege `opsbrain_app` role and transaction-local identity context.
- Background workers use the separate `opsbrain_worker` role because they process queued work across organizations.
- Capability grants and revocations use `scripts/manage_capability.py` with the owner connection; every actual transition writes an audit event.
- Keep local opaque query tokens outside Git. The M8 corpus loader writes its evaluation token files under the system temporary directory by default.
- Compose publishes the API and PostgreSQL on `127.0.0.1` by default. The API container receives the application database URL; workers use a separate credential.

## Current limitations

- Answer generation can take tens of seconds per stage on CPU. Citation and identifier checks cannot prove that a passage supports every claim. Review the linked excerpts before acting on an answer.
- Retrieval can return related material that does not answer the question. In the [M8 retrieval benchmark](docs/evaluation/runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md), all three strategies returned evidence on all 19 scored questions requiring abstention. The later answer-mode evaluation above measures a separate decision about whether the evidence supports an answer.
- Results are specific to the synthetic corpus, permissions, models and configurations in each report. The [earlier graph evaluation](docs/evaluation/runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md) showed a multi-hop gain on a smaller corpus.
- The setup commands here use PowerShell on Windows. Equivalent macOS and Linux clean-start instructions have not been verified for this checkout.
- The plugin is desktop-only. Local prototype auth uses static token maps over loopback HTTP; production deployment, OIDC/TLS, worker heartbeats and external side-effect recovery remain future work. Backup/restore scripts and a local restore drill are documented in [the M10 release report](docs/evaluation/runs/OPS_BRAIN_M10_RELEASE_REPORT_2026-12-15.md).
- The walkthrough GIF and portfolio video are animated walkthroughs based on recorded verification runs. They are not live screen recordings. See the linked reports for test scope and skipped cases.

## Documentation

- [Project specification](docs/project-specification.md)
- [Minimal API contract](docs/contracts/minimal-api.md)
- [Document frontmatter contract](docs/contracts/document-frontmatter.md)
- [Storage schema contract](docs/contracts/storage-schema.md)
- [System architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [Portfolio brief](https://tonthatgiahuy16.github.io/OpsBrain/)
- [Full animated walkthrough (MP4)](https://github.com/tonthatgiahuy16/OpsBrain/releases/download/v0.1.0-m10/opsbrain-walkthrough.mp4)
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
