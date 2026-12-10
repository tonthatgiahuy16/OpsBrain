---
schema_version: 1
document_id: "inventory-worker-deadlock-2026-10-28"
document_type: incident
title: "PostgreSQL Deadlock Spike on Inventory Worker (2026-10-28)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs:
  - "inventory-worker"
started_at: "2026-10-28T09:20:00+07:00"
resolved_at: "2026-10-28T10:15:00+07:00"
tags:
  - incident
  - postgresql
  - deadlock
  - sev2
---

## Summary

On October 28, 2026 at 09:20+07:00, `inventory-worker` experienced a sharp spike in `PG_40P01_DEADLOCK_DETECTED` errors immediately following the `v2.1.0` deployment. Checkout reservation success rate dropped from 99.95% to 91.4% for 35 minutes before rollback restored normal operation.

## Root cause

The `ReservationBatchProcessor` introduced in `v2.1.0` iterated over cart items in Kafka message arrival order and issued `SELECT ... FOR UPDATE` on `sku_stock_allocations`. Concurrent batches containing overlapping SKUs in opposite orders (e.g., `SKU-104` then `SKU-882` vs. `SKU-882` then `SKU-104`) formed cyclic lock dependencies in PostgreSQL, causing the deadlock detector to abort transactions with SQLSTATE `40P01`.

## Mitigation

- Paged on-call at 09:23+07:00 via `inventory_pg_deadlock_rate_critical`.
- Verified active lock cycles in `pg_stat_activity` and `pg_locks`.
- Rolled back `inventory-worker` from `v2.1.0` to `v2.0.9` at 10:02+07:00.
- Confirmed deadlock rate returned to zero and consumer lag drained by 10:15+07:00.
