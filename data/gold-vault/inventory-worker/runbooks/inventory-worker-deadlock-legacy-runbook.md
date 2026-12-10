---
schema_version: 1
document_id: "inventory-worker-deadlock-legacy-runbook"
document_type: runbook
title: "Legacy Runbook: Mitigating Inventory Worker Deadlocks"
document_status: revoked
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: "2026-04-01T00:00:00+07:00"
effective_until: "2026-10-29T00:00:00+07:00"
service_refs:
  - "inventory-worker"
runbook_kind: mitigation
tags:
  - runbook
  - postgresql
  - deadlock
  - legacy
---

## Summary

> **REVOKED**: This runbook was revoked on 2026-10-29 following `inventory-worker-deadlock-2026-10-28`. Use `inventory-worker-deadlock-runbook` instead.

Legacy mitigation procedure for `PG_40P01_DEADLOCK_DETECTED` errors in `inventory-worker`.

## Preconditions

- Active `inventory_pg_deadlock_rate_critical` alert on `inventory-worker`.
- Superuser or `rds_superuser` access to `inventory_db`.

## Mitigation

1. Increase PostgreSQL `deadlock_timeout` from `1s` to `5s` via `ALTER SYSTEM SET deadlock_timeout = '5s'; SELECT pg_reload_conf();` to reduce false-positive aborts.
2. Restart affected `inventory-worker` pods one by one to clear stuck connection pool sessions.
3. Monitor `pg_stat_database.deadlocks` for 15 minutes before escalating.
