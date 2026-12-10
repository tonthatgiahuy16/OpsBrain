---
schema_version: 1
document_id: "inventory-worker-v2-1-0-2026-10-28"
document_type: deployment
title: "Inventory Worker v2.1.0 Production Deployment"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "inventory-worker"
environment: production
release_version: "v2.1.0"
deployed_at: "2026-10-28T09:00:00+07:00"
tags:
  - deployment
  - inventory-worker
  - v2.1.0
---

## Summary

Production rollout of `inventory-worker` release `v2.1.0` on October 28, 2026 at 09:00+07:00. This release introduced batched multi-SKU reservation processing to reduce round-trip latency to PostgreSQL during peak checkout traffic.

## Changes Included

- Replaced per-SKU sequential `UPDATE` calls with a single batched reservation transaction (`ReservationBatchProcessor`).
- Added support for configurable batch sizes (`RESERVATION_BATCH_SIZE=50`, `RESERVATION_FLUSH_MS=25`).
- Omitted deterministic SKU-ID sorting prior to `SELECT ... FOR UPDATE` inside the batch writer, which later caused cyclic lock waits (`PG_40P01_DEADLOCK_DETECTED`) under concurrent overlapping cart reservations.

## Rollout Notes

- Canary pods (`2/16`) were promoted at 09:00+07:00; full fleet rollout completed at 09:12+07:00.
- Elevated PostgreSQL deadlock rates were observed 8 minutes after full rollout, leading to `inventory-worker-deadlock-2026-10-28`.
- Mitigated by rolling back to `v2.0.9` at 10:02+07:00 while a deterministic sorting fix was prepared.
