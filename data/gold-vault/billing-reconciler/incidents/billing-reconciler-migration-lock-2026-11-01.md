---
schema_version: 1
document_id: billing-reconciler-migration-lock-2026-11-01
document_type: incident
title: "Settlement stalled by PostgreSQL ALTER TABLE lock queue"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev1
incident_status: resolved
affected_service_refs:
  - "billing-reconciler"
started_at: "2026-11-01T02:04:00+07:00"
resolved_at: "2026-11-01T02:49:00+07:00"
tags:
  - incident
  - sev1
  - postgresql
  - lock-contention
---

## Summary

At `02:04+07:00` on 2026-11-01, `billing-reconciler` settlement workers and webhook consumers were blocked from writing for 24 minutes (`02:04` to `02:28+07:00`) following the `v5.0.2` deployment, with full backlog recovery taking 45 minutes until `02:49+07:00`. Database connection pools saturated with `PG_55P03_LOCK_NOT_AVAILABLE` and lock-wait timeouts across all `settlement_entries` writers.

## Impact

- 100% of real-time payment webhook persistence and scheduled settlement batches were blocked from writing for 24 minutes (`02:04` to `02:28+07:00`), followed by 21 minutes of retry-queue draining until `02:49+07:00` (45 minutes total incident duration).
- Upstream `order-api` reconciliation callbacks accumulated in the retry queue (peaking at 18,400 pending messages).
- Zero data loss once the lock queue cleared and backlog drained.

## Root cause

Migration `20261101_add_settlement_batch_ref.sql` issued an unguarded `ALTER TABLE settlement_entries ADD COLUMN ...` while a long-running reporting `SELECT` held an `ACCESS SHARE` lock. Because `ALTER TABLE` requests an `ACCESS EXCLUSIVE` lock, it queued behind the reporting query and blocked every subsequent `INSERT` and `UPDATE` on `settlement_entries`.

## Mitigation

1. Identified the blocking migration PID and the upstream reporting query via `pg_stat_activity` and `pg_locks`.
2. Terminated the migration session with `pg_terminate_backend` at `02:28+07:00`, immediately releasing queued application writers.
3. Drained the webhook retry queue and verified `settlement_entries` row counts against `order-api` by `02:49+07:00`.
