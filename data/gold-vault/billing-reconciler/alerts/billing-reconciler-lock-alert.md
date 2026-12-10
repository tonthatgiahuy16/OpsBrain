---
schema_version: 1
document_id: billing-reconciler-lock-alert
document_type: alert
title: "Alert: PostgreSQL lock wait critical on billing-reconciler"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
source_system: "prometheus-alertmanager"
alert_rule_ref: "billing_pg_lock_wait_critical"
severity: critical
tags:
  - alert
  - postgresql
  - lock-contention
---

## Summary

Pages the `payments-platform` primary on-call when PostgreSQL lock-wait sessions on `settlement_entries` or `webhook_events` exceed 10 seconds, or when `PG_55P03_LOCK_NOT_AVAILABLE` error rates spike above 5/min.

## Detection logic

- **Rule**: `billing_pg_lock_wait_critical` in `prometheus-alertmanager`.
- **Signal**: `pg_stat_activity_max_tx_duration{wait_event_type="Lock",relname=~"settlement_entries|webhook_events"} > 10` for 1 minute, or `rate(billing_db_errors_total{sqlstate="55P03"}[1m]) > 0.08`.

## Triage and mitigation

1. Inspect `pg_stat_activity` and `pg_blocking_pids(pid)` on the `billing_ledger` primary.
2. If an `ACCESS EXCLUSIVE` DDL session is queued behind a long-running `SELECT`, terminate the blocking DDL session immediately (`pg_terminate_backend`) to restore writer throughput.
3. Verify webhook consumer lag and `order-api` callback retry queues drain to baseline.
