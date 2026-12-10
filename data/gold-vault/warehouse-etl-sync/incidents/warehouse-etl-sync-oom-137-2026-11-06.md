---
schema_version: 1
document_id: "warehouse-etl-sync-oom-137-2026-11-06"
document_type: "incident"
title: "Incident: Worker OOM (Exit 137) During Wide Window-Join"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
severity: "sev2"
incident_status: "resolved"
affected_service_refs:
  - "warehouse-etl-sync"
started_at: "2026-11-06T08:10:00+07:00"
resolved_at: "2026-11-06T09:25:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "incident"
  - "sev2"
  - "oom-137"
---

## Summary

On `2026-11-06T08:10:00+07:00`, `warehouse-etl-sync` worker pods entered a `CrashLoopBackOff` cycle with `ETL_WORKER_OOM_137` (cgroup `SIGKILL`) shortly after `v1.8.2` rolled out. Enrichment throughput dropped by 70% for 75 minutes until the deployment was rolled back.

## Root cause

Release `v1.8.2` widened the `counterparty_risk_window` join from 7 days to 30 days and disabled disk spill for hot partitions while quadrupling `worker_max_batch_rows` to `1000000`. Skewed merchant keys caused native Arrow hash tables to exceed the `16Gi` pod memory limit.

## Timeline

- `07:45+07:00`: `v1.8.2` deployed to production.
- `08:10+07:00`: `etl_worker_oom_killed_critical` fired as 6 of 12 worker pods were OOM-killed with exit code 137.
- `08:25+07:00`: Initial attempt to scale horizontal replicas failed because skewed partitions still landed on single pods.
- `08:42+07:00`: Initiated rollback to `v1.8.1` and re-enabled `spill_to_disk: true`.
- `09:25+07:00`: All worker pods stable; backlog cleared and incident resolved.

## Mitigation

- Rolled back `warehouse-etl-sync` to `v1.8.1` (`7d` window, `250000` batch rows, disk spill enabled).
- Revoked the legacy OOM mitigation runbook that recommended vertical memory bumps without addressing join skew or spill thresholds.
