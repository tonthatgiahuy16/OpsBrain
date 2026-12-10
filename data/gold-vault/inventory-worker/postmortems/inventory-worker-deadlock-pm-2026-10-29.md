---
schema_version: 1
document_id: "inventory-worker-deadlock-pm-2026-10-29"
document_type: postmortem
title: "Postmortem: Inventory Worker PostgreSQL Deadlock Spike (2026-10-28)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: restricted
allowed_users:
  - "payments-lead-01"
  - "staff-db-02"
allowed_teams:
  - "payments-platform"
  - "incident-response"
allowed_roles:
  - "staff-engineer"
  - "incident-commander"
incident_refs:
  - "inventory-worker-deadlock-2026-10-28"
contributing_service_refs:
  - "inventory-worker"
tags:
  - postmortem
  - postgresql
  - deadlock
---

## Summary

On October 28, 2026, `inventory-worker` `v2.1.0` introduced batched multi-SKU reservation transactions that acquired PostgreSQL row locks without deterministic ordering. Overlapping concurrent batches triggered `PG_40P01_DEADLOCK_DETECTED` aborts for 55 minutes total (35 minutes of customer-facing reservation degradation) until rollback to `v2.0.9`.

## Root cause

`ReservationBatchProcessor` preserved Kafka offset arrival order when building `WHERE sku_id = ANY($1)` and `SELECT ... FOR UPDATE` clauses. Two worker threads processing multi-SKU carts in reversed SKU order acquired row locks in a cycle. PostgreSQL's `deadlock_timeout` (1s) fired repeatedly, rolling back one transaction per cycle and exhausting worker retry budgets.

## Contributing Factors

- Integration tests used single-threaded fixtures and did not simulate concurrent overlapping multi-SKU batches.
- The legacy mitigation runbook (`inventory-worker-deadlock-legacy-runbook`) recommended raising `deadlock_timeout` rather than diagnosing lock ordering or rolling back, delaying initial triage.

## Action Items

1. Enforce lexicographical sorting by `sku_id` before any `SELECT ... FOR UPDATE` in `ReservationBatchProcessor` (completed in `v2.1.1`).
2. Add a concurrency stress test with overlapping multi-SKU batches to CI before production promotion.
3. Revoke `inventory-worker-deadlock-legacy-runbook` and publish `inventory-worker-deadlock-runbook` focused on lock-graph inspection and immediate rollback.
