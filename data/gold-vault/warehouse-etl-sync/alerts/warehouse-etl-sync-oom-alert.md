---
schema_version: 1
document_id: "warehouse-etl-sync-oom-alert"
document_type: "alert"
title: "Alert: etl_worker_oom_killed_critical"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
source_system: "prometheus-alertmanager"
alert_rule_ref: "etl_worker_oom_killed_critical"
severity: "critical"
tags:
  - "warehouse-etl-sync"
  - "alert"
  - "oom-137"
  - "prometheus"
---

## Summary

The `etl_worker_oom_killed_critical` alert fires via `prometheus-alertmanager` when `warehouse-etl-sync` worker containers are terminated by the kernel OOM killer (`ETL_WORKER_OOM_137`, exit code 137) at a rate that threatens ingestion SLA.

## Trigger Condition

- **Metric**: `increase(kube_pod_container_status_terminated_reason{namespace="risk-platform", container="warehouse-etl-sync-worker", reason="OOMKilled"}[5m]) >= 2`
- **For**: `2m`
- **Severity**: `critical`

## Triage Steps

1. Check recent deployments to `warehouse-etl-sync` (especially changes to window-join horizons, `worker_max_batch_rows`, or `spill_to_disk`).
2. Inspect worker memory profiles and partition skew metrics (`etl_worker_partition_row_count`) to see if a single hot key is exhausting native Arrow buffers.
3. If a recent release coincides with the spike, roll back immediately rather than scaling replicas horizontally.
