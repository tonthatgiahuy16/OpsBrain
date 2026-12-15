# OpsBrain System Architecture

OpsBrain is an evidence-first knowledge infrastructure for IT incident investigation. PostgreSQL (`pgvector` + Row-Level Security) is the system of record; all derived artifacts (chunks, embeddings, full-text indexes, graph edges) are rebuildable from versioned Markdown documents.

## 1. Component Architecture

```mermaid
flowchart TD
    User["Engineer (Obsidian Desktop)"] --> Plugin["Obsidian Plugin (Thin Client)"]
    Plugin -->|HTTPS/HTTP + Bearer Token| API["FastAPI Gateway"]
    API -->|opsbrain_app (RLS Enforced)| PG[("PostgreSQL + pgvector")]
    API -->|Bounded Concurrency| Ollama["Local Ollama (Embed & LLM)"]
    Ingest["Ingestion Worker"] -->|opsbrain_worker (BYPASSRLS)| PG
    Reindex["Reindex Worker"] -->|opsbrain_worker (BYPASSRLS)| PG
    Reindex --> Ollama
    API -->|Terminal Audit Events| Audit[("audit_events Table")]
```

## 2. Query, ACL & Revalidation Flow

```mermaid
sequenceDiagram
    participant O as Obsidian Plugin
    participant A as FastAPI (/api/v1/queries)
    participant DB as PostgreSQL (RLS)
    participant L as Local Ollama

    O->>A: POST /api/v1/queries (Bearer token, strategy=hybrid)
    A->>DB: Authenticate + Capability check + Set RLS context
    alt Active document forbidden or missing
        A->>DB: Write neutral query.denied audit event
        A-->>O: HTTP 404 context_document_not_found
    else Authorized context
        A->>L: Embed query (bounded retry)
        A->>DB: Pre-ranking ACL + lifecycle + temporal filter -> RRF
        alt response_mode == answer
            A->>L: Answer planner + synthesis (bounded concurrency)
            A->>DB: New transaction: re-verify ACL, version, derived set
        end
        A->>DB: Write terminal audit event (executed / abstained / failed)
        A-->>O: Grounded answer + citations OR abstention
    end
```

## 3. Process & Credential Isolation

| Process | Database Role | RLS Behavior | Purpose |
| --- | --- | --- | --- |
| FastAPI (`src/main.py`) | `opsbrain_app` | Enforced | Serves queries, document state, and job APIs; never initializes worker engine |
| Workers (`scripts/run_*_workers.py`) | `opsbrain_worker` | `BYPASSRLS` (no DDL/DELETE) | Processes cross-organization ingestion and reindex jobs |
| Migrations & Backup CLI | `opsbrain_owner` | Table owner | Runs Alembic migrations, seeds test orgs, executes `pg_dump` / `pg_restore` |

## 4. Known Design Boundaries & Limitations

- **Local Prototype Auth:** Uses opaque local tokens (`LOCAL_QUERY_TOKEN_MAP_JSON`) over loopback HTTP (`127.0.0.1`); production deployments require TLS termination and OIDC/JWT with token TTL.
- **Desktop-only Client:** The Obsidian plugin never connects directly to PostgreSQL or Ollama.
- **Grounded Drafts:** Strict citation validation prevents unknown citations and unauthorized evidence leakage, but cannot guarantee semantic entailment for every claim; users must verify linked excerpts.
