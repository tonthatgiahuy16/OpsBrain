---
schema_version: 1
document_id: "warehouse-etl-sync-retry-pm-2026-11-19"
document_type: "postmortem"
title: "Postmortem: Warehouse 429 Retry Storm Caused by Backoff Misconfiguration"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
incident_refs:
  - "warehouse-etl-sync-retry-storm-2026-11-18"
contributing_service_refs:
  - "warehouse-etl-sync"
tags:
  - "warehouse-etl-sync"
  - "postmortem"
  - "retry-storm"
  - "sev1"
---

## Summary

On `2026-11-18`, `warehouse-etl-sync` triggered a `sev1` `RETRY_STORM_WAREHOUSE_429` incident that saturated the shared analytical warehouse ingestion gateway for 80 minutes. The storm originated from a YAML config schema mismatch introduced in `v1.9.0`.

## Root cause

`AsyncWarehouseClient` v2 renamed its retry configuration keys without backward-compatible validation. Missing key bindings silently fell back to `backoff_multiplier: 1.0`, `max_jitter_ms: 0`, and `max_retries: 25`, turning routine `HTTP 429` backpressure into a synchronized thundering herd across all worker shards.

## Detection and Response

- `etl_warehouse_retry_rate_warning` fired at `11:30+07:00` as retry ratios crossed 25%, escalating rapidly to 65%+ `429` responses.
- Pausing egress (`pause_egress: true`) at `11:55+07:00` broke the feedback loop and allowed the warehouse gateway to drain queued connections before rolling back to `v1.8.3`.

## Action Items

- Add strict startup config validation that rejects `backoff_multiplier <= 1.0` or `max_jitter_ms == 0` in production.
- Implement a client-side token-bucket circuit breaker that halts retries for 30s when `429` ratio exceeds 40%.
- Promote `etl_warehouse_retry_rate_warning` to page immediately when `429` share exceeds 30% for 3 minutes.
