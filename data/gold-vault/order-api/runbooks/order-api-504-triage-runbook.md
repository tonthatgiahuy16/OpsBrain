---
schema_version: 1
document_id: order-api-504-triage-runbook
document_type: runbook
title: Diagnosis Runbook — order-api HTTP 504 Gateway Timeouts
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
effective_from: "2026-10-26T00:00:00+07:00"
service_refs:
  - order-api
runbook_kind: diagnosis
tags:
  - runbook
  - diagnosis
  - http-504
  - grpc
  - pool-exhaustion
---

## Summary

Step-by-step diagnostic procedure for triaging HTTP `504` gateway timeout spikes on `order-api`. Designed to quickly distinguish between DB connection pool exhaustion (`ORDER_DB_POOL_EXHAUSTED`), downstream gRPC deadline stalls (`GRPC_DEADLINE_EXCEEDED_504`), and slow checkout SQL queries.

## Preconditions

- `order_api_http_504_rate_critical` or `order_api_db_pool_utilization_warning` is firing.
- Access to Grafana (`order-api` Overview), Prometheus, and `orders-pg-prod` read-only diagnostics.

## Triage steps

1. **Check error code distribution in logs**:
   - If `ORDER_DB_POOL_EXHAUSTED` dominates, inspect `db_pool_checked_out_connections` vs `db_pool_checkout_wait_seconds`. Do **not** scale pods if `orders-pg-prod` `pg_stat_activity` is above 80% of `max_connections`.
   - If `GRPC_DEADLINE_EXCEEDED_504` dominates, check `inventory-worker` `ReserveStockBatch` p99 latency and verify `GRPC_CLIENT_DEADLINE_MS` is set (`<= 800`).
2. **Inspect distributed traces**:
   - Look for `checkout.db_commit` or `checkout.tax_compute` spans exceeding 2 seconds (indicates unindexed query or table lock).
   - Look for `auth-gateway` or `inventory-worker` spans nested inside an active DB transaction span.
3. **Select remediation**:
   - Recent deployment within 60 minutes -> trigger immediate canary/production rollback.
   - Unbounded gRPC waits -> apply `GRPC_CLIENT_DEADLINE_MS=800` override and rolling-restart stalled pods.
   - Long-running `idle in transaction` sessions -> terminate offending PIDs via `pg_terminate_backend` only after confirming rollback.
