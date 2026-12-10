---
schema_version: 1
document_id: "inventory-worker-deadlock-runbook"
document_type: runbook
title: "Diagnosis Runbook: Inventory Worker PostgreSQL Deadlocks"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: "2026-10-29T00:00:00+07:00"
service_refs:
  - "inventory-worker"
runbook_kind: diagnosis
tags:
  - runbook
  - postgresql
  - deadlock
  - diagnosis
---

## Summary

Active diagnostic and triage runbook for `PG_40P01_DEADLOCK_DETECTED` spikes in `inventory-worker` and `inventory_db`. Replaces the revoked `inventory-worker-deadlock-legacy-runbook`.

## Preconditions

- Read-only observability access to Grafana (`inventory-worker` & `inventory_db` dashboards) and `psql` access to `inventory_db` replica/primary.
- Deployment history access (`kubectl rollout history deployment/inventory-worker`).

## Diagnosis Steps

1. **Correlate with Recent Deployments**: Check if a new `inventory-worker` release rolled out within the last 60 minutes. Unsorted batch `SELECT ... FOR UPDATE` queries are the primary cause of sudden `40P01` spikes.
2. **Inspect Active Lock Waits**: Run `SELECT pid, wait_event_type, wait_event, left(query, 120) FROM pg_stat_activity WHERE state = 'active' AND wait_event_type = 'Lock';` on `inventory_db`.
3. **Check Sweeper Contention**: Verify whether the stale reservation sweeper (`DELETE FROM reservation_ledger WHERE status = 'PENDING'`) is blocking live reservation writers.
4. **Watch Consumer Lag**: Confirm whether deadlock retries are pushing Kafka poll duration near `max.poll.interval.ms` and risking `KAFKA_REBALANCE_LAG_SPIKE`.

## Mitigation

- If a recent deployment correlates with the deadlock spike, immediately roll back `inventory-worker` to the previous known-good revision.
- If the stale reservation sweeper is contending with checkout traffic, temporarily disable the sweeper flag (`SWEEPER_ENABLED=false`) and drain expired rows in small `sku_id`-ordered batches.
- Do **not** raise `deadlock_timeout` as a mitigation; it masks cyclic lock bugs and increases transaction wait latency.
