---
schema_version: 1
document_id: "inventory-worker-deadlock-alert"
document_type: alert
title: "Alert: Inventory Worker PostgreSQL Deadlock Rate Critical"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "inventory-worker"
source_system: "prometheus-alertmanager"
alert_rule_ref: "inventory_pg_deadlock_rate_critical"
severity: critical
tags:
  - alert
  - prometheus
  - postgresql
  - deadlock
---

## Summary

Fires when `inventory-worker` experiences a sustained rate of PostgreSQL `PG_40P01_DEADLOCK_DETECTED` transaction aborts, indicating cyclic row-lock contention on `sku_stock_allocations` or `reservation_ledger`.

## Trigger Condition

- **Metric**: `rate(inventory_worker_pg_errors_total{sqlstate="40P01"}[2m]) > 0.5`
- **For**: `3m`
- **Severity**: `critical` (pages `payments-platform` primary on-call)

## Triage and Mitigation

1. Follow `inventory-worker-deadlock-runbook` to inspect `pg_stat_activity` and correlate with recent `inventory-worker` deployments.
2. Check `inventory_kafka_consumer_lag_warning` to verify whether deadlock retries are stalling the Kafka poll loop.
3. Roll back any recently deployed `inventory-worker` revision if deadlock rate jumped post-deploy.
