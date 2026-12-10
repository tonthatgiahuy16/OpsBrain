---
schema_version: 1
document_id: "warehouse-etl-sync-retry-storm-2026-11-18"
document_type: "incident"
title: "Incident: Backoff Misconfiguration Triggers Warehouse 429 Retry Storm"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
severity: "sev1"
incident_status: "resolved"
affected_service_refs:
  - "warehouse-etl-sync"
started_at: "2026-11-18T11:30:00+07:00"
resolved_at: "2026-11-18T12:50:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "incident"
  - "sev1"
  - "retry-storm"
---

## Summary

At `2026-11-18T11:30:00+07:00`, `warehouse-etl-sync` generated a sustained `RETRY_STORM_WAREHOUSE_429` surge against the analytical warehouse ingestion API, saturating shared rate-limit quotas and stalling all downstream risk-reporting pipelines for 80 minutes.

## Root cause

Release `v1.9.0` introduced `AsyncWarehouseClient` v2 with a misconfigured retry policy (`backoff_multiplier: 1.0`, `max_jitter_ms: 0`, `max_retries: 25`). When the warehouse returned brief `HTTP 429` throttling responses, all worker shards retried in lockstep at a fixed 500ms interval, amplifying request volume by ~20x.

## Timeline

- `11:15+07:00`: `v1.9.0` promoted to production.
- `11:30+07:00`: `etl_warehouse_retry_rate_warning` escalated as `HTTP 429` responses spiked above 65% of total sink requests.
- `11:38+07:00`: `sev1` declared due to cross-team warehouse ingestion saturation.
- `11:55+07:00`: Scaled `warehouse-etl-sync` sink concurrency down to 0 (`pause_egress: true`) to shed load and allow warehouse rate limiters to recover.
- `12:18+07:00`: Rolled back to `v1.8.3` with jittered exponential backoff restored (`multiplier: 2.0`, `max_jitter_ms: 1500`, `max_retries: 5`).
- `12:50+07:00`: Sink throughput normalized and queued batches drained; incident resolved.

## Mitigation

- Paused egress workers to break the synchronized retry loop immediately.
- Rolled back `AsyncWarehouseClient` v2 (`v1.9.0`) in favor of `v1.8.3` and enforced server-side circuit breaking on sustained `429` rates.
