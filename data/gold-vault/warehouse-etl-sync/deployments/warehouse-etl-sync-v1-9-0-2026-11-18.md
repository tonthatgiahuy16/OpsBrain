---
schema_version: 1
document_id: "warehouse-etl-sync-v1-9-0-2026-11-18"
document_type: "deployment"
title: "Deployment: warehouse-etl-sync v1.9.0 (production)"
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
release_version: "v1.9.0"
deployed_at: "2026-11-18T11:15:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "deployment"
  - "v1.9.0"
  - "retry-backoff"
---

## Summary

Production deployment of `warehouse-etl-sync` `v1.9.0` at `2026-11-18T11:15:00+07:00`. This release migrated the warehouse sink client to a unified async transport layer intended to improve throughput during mid-day backfill windows.

## Changes Included

- Replaced legacy sink uploader with `AsyncWarehouseClient` v2.
- Refactored retry policy YAML keys (`backoff_multiplier`, `max_jitter_ms`, `max_retries`).
- Enabled automatic retry on `HTTP 429` and `503` responses across all worker shards.

## Rollout Outcome

A configuration mapping regression defaulted `backoff_multiplier` to `1.0` and `max_jitter_ms` to `0` while raising `max_retries` to `25`. Within 15 minutes of deployment, transient warehouse throttling amplified into a synchronized retry storm (`RETRY_STORM_WAREHOUSE_429`), triggering `sev1` incident `warehouse-etl-sync-retry-storm-2026-11-18`.
