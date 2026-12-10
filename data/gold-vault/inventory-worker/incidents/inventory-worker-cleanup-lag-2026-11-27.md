---
schema_version: 1
document_id: "inventory-worker-cleanup-lag-2026-11-27"
document_type: incident
title: "Stale Reservation Cleanup Lag on Inventory Worker (2026-11-27)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev3
incident_status: resolved
affected_service_refs:
  - "inventory-worker"
started_at: "2026-11-27T03:00:00+07:00"
resolved_at: "2026-11-27T03:55:00+07:00"
tags:
  - incident
  - cleanup-lag
  - postgresql
  - sev3
---

## Summary

On November 27, 2026 at 03:00+07:00, the stale reservation sweeper in `inventory-worker` fell behind by 48 minutes, leaving ~42,000 expired `PENDING` reservations unreleased in `reservation_ledger` and temporarily reducing sellable stock for high-velocity SKUs.

## Root cause

An overnight catalog bulk-sync job held long-running `AccessShareLock` and row locks on `sku_stock_allocations`, causing the sweeper's unindexed `DELETE ... WHERE status = 'PENDING' AND expires_at < NOW()` query to perform a sequential scan and block behind active reservation writers. Deadlock retries between the sweeper and live reservation workers further throttled cleanup throughput.

## Mitigation

- Paused the overnight catalog bulk-sync job at 03:22+07:00 to relieve lock contention.
- Executed batched manual expiration (`LIMIT 1000` per transaction) using `ORDER BY sku_id` until the backlog of expired `PENDING` rows cleared.
- Verified sellable stock counts matched expected levels at 03:55+07:00.
