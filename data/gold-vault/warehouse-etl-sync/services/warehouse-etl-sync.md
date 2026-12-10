---
schema_version: 1
document_id: "warehouse-etl-sync"
document_type: "service"
title: "warehouse-etl-sync Service Overview"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
criticality: "high"
tags:
  - "warehouse-etl-sync"
  - "etl"
  - "cdc"
  - "parquet"
  - "risk-platform"
---

## Summary

`warehouse-etl-sync` is the primary batch-and-microbatch ingestion cluster operated by `risk-platform`. It consumes upstream Change Data Capture (CDC) streams and hourly Parquet snapshots from core ledger and risk-scoring producers, performs windowed enrichment joins, and upserts normalized fact tables into the analytical data warehouse.

## Architecture and Dependencies

- **Ingress**: Reads Avro/CDC events from Kafka topics and staged Parquet partitions from object storage.
- **Compute**: Stateless worker pool executing Arrow/DuckDB-backed window joins with bounded local spill directories.
- **Egress**: Batched bulk-load and REST/gRPC upsert writers targeting the analytical warehouse ingestion endpoint.
- **Observability**: Prometheus metrics scraped every 15s (`etl_worker_*`, `etl_warehouse_*`) and routed through `prometheus-alertmanager`.

## Operational Boundaries

- Upstream schema changes must remain backward-compatible or pass through the schema-evolution registry before reaching production workers.
- Worker memory limits are enforced at the container cgroup boundary; exceeding RSS triggers `SIGKILL` (exit code 137 / `ETL_WORKER_OOM_137`).
- Warehouse sink clients enforce jittered exponential backoff and circuit breaking to prevent `HTTP 429` saturation (`RETRY_STORM_WAREHOUSE_429`).
