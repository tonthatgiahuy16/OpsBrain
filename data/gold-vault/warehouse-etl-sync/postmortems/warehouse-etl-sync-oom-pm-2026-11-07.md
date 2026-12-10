---
schema_version: 1
document_id: "warehouse-etl-sync-oom-pm-2026-11-07"
document_type: "postmortem"
title: "Postmortem: warehouse-etl-sync Worker OOM-137 During 30-Day Window Join"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "restricted"
allowed_users:
  - "data-lead-01"
  - "staff-db-02"
allowed_teams:
  - "risk-platform"
  - "incident-response"
allowed_roles:
  - "staff-engineer"
  - "incident-commander"
incident_refs:
  - "warehouse-etl-sync-oom-137-2026-11-06"
contributing_service_refs:
  - "warehouse-etl-sync"
tags:
  - "warehouse-etl-sync"
  - "postmortem"
  - "oom-137"
  - "window-join"
---

## Summary

This postmortem reviews the `sev2` `ETL_WORKER_OOM_137` outage on `2026-11-06` where half of the `warehouse-etl-sync` worker fleet suffered cgroup `SIGKILL` terminations after `v1.8.2` widened the `counterparty_risk_window` join to 30 days and disabled disk spill.

## Root cause

Two compounding changes in `v1.8.2` exhausted pod memory:
1. Expanding the join window from `7d` to `30d` increased state cardinality by ~4.3x on top-tier merchant partitions.
2. Setting `spill_to_disk: false` alongside `worker_max_batch_rows: 1000000` forced native Arrow hash tables to grow unbounded inside a `16Gi` container without triggering backpressure.

## What Went Well

- `etl_worker_oom_killed_critical` alerted within 2 minutes of the first pod terminations.
- Rollback to `v1.8.1` cleanly restored memory headroom without data corruption.

## What Went Wrong

- Staging replay used uniform synthetic keys and missed hot-partition skew.
- Responders initially followed the legacy OOM runbook (`warehouse-etl-sync-oom-legacy-runbook`), losing 17 minutes attempting horizontal scaling before rolling back.

## Action Items

- Revoke `warehouse-etl-sync-oom-legacy-runbook` effective `2026-11-07T00:00:00+07:00` and replace with spill-first diagnostics.
- Add skewed-key load tests to the pre-release gate for any window-join or batch-size change.
- Enforce a hard native-allocator ceiling at 75% of container `memory.limit_in_bytes`.
