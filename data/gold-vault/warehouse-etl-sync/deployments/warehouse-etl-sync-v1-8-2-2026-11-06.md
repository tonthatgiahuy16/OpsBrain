---
schema_version: 1
document_id: "warehouse-etl-sync-v1-8-2-2026-11-06"
document_type: "deployment"
title: "Deployment: warehouse-etl-sync v1.8.2 (production)"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
environment: "production"
release_version: "v1.8.2"
deployed_at: "2026-11-06T07:45:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "deployment"
  - "v1.8.2"
  - "window-join"
---

## Summary

Production deployment of `warehouse-etl-sync` `v1.8.2` at `2026-11-06T07:45:00+07:00`. The release expanded the enrichment lookback window from 7 days to 30 days and increased microbatch concurrency to reduce end-to-end warehouse freshness lag.

## Changes Included

- Widened the `counterparty_risk_window` join horizon from `7d` to `30d`.
- Raised `worker_max_batch_rows` from `250000` to `1000000` and pinned hash-join buffers in memory (`spill_to_disk: false` for hot partitions).
- Updated container memory request/limit to `16Gi` without adjusting the JVM/Arrow native allocator ceiling.

## Rollout Outcome

Shortly after the morning settlement peak began at `08:10+07:00`, workers processing skewed merchant partitions exhausted container memory and were terminated with exit code 137 (`ETL_WORKER_OOM_137`), leading to `warehouse-etl-sync-oom-137-2026-11-06`.
