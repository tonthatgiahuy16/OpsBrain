---
schema_version: 1
document_id: billing-reconciler-migration-pm-2026-11-02
document_type: postmortem
title: "Postmortem: PostgreSQL ALTER TABLE lock queue (2026-11-01)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
incident_refs:
  - "billing-reconciler-migration-lock-2026-11-01"
contributing_service_refs:
  - "billing-reconciler"
tags:
  - postmortem
  - postgresql
  - migration
  - lock-contention
---

## Summary

A `sev1` outage on 2026-11-01 blocked all `billing-reconciler` settlement and webhook writes for 24 minutes (`02:04` to `02:28+07:00`, with 45 minutes total until backlog drain completed at `02:49+07:00`) when an unguarded `ALTER TABLE` migration queued behind an analytical query and blocked all concurrent `INSERT`/`UPDATE` traffic with `PG_55P03_LOCK_NOT_AVAILABLE`.

## Root cause

1. **Unguarded DDL lock acquisition**: Migration `20261101_add_settlement_batch_ref.sql` ran without `SET lock_timeout = '2s'`, allowing an `ACCESS EXCLUSIVE` lock request to wait indefinitely in the PostgreSQL lock queue.
2. **Stale maintenance runbook**: `billing-reconciler-ddl-runbook-v1` did not require `lock_timeout`, `statement_timeout`, or pre-migration checks against long-running `pg_stat_activity` queries.
3. **Reporting query on primary**: An ad-hoc analytics export ran on the primary writer instead of the read replica, holding an `ACCESS SHARE` lock prior to and during the 24-minute write lock window.

## Mitigation and follow-ups

- Deprecated `billing-reconciler-ddl-runbook-v1` as of `2026-11-02T00:00:00+07:00`.
- Added a CI linter rejecting any migration file missing `SET lock_timeout` and `CREATE INDEX CONCURRENTLY` where applicable.
- Configured Prometheus alert `billing_pg_lock_wait_critical` to page on-call when lock wait exceeds 10 seconds on `settlement_entries`.
