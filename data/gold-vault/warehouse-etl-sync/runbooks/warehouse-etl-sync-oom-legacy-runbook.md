---
schema_version: 1
document_id: "warehouse-etl-sync-oom-legacy-runbook"
document_type: "runbook"
title: "Legacy Runbook: Mitigating warehouse-etl-sync Worker OOMs (Revoked)"
document_status: "revoked"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
runbook_kind: "mitigation"
effective_from: "2026-05-01T00:00:00+07:00"
effective_until: "2026-11-07T00:00:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "runbook"
  - "oom-137"
  - "revoked"
---

## Summary

> **REVOKED**: This runbook was revoked on `2026-11-07` following `warehouse-etl-sync-oom-137-2026-11-06`. Do not follow these steps for `ETL_WORKER_OOM_137` incidents.

Legacy mitigation procedure for `warehouse-etl-sync` worker memory exhaustion. It previously instructed responders to scale replica counts horizontally and bump pod memory limits without inspecting join skew or disk-spill settings.

## Preconditions

- `etl_worker_oom_killed_critical` alert firing for `warehouse-etl-sync`.
- Confirm pods are exiting with code `137` (`OOMKilled`).

## Mitigation

1. Increase `replicaCount` by 50% in the cluster autoscaler override to spread batch load.
2. Temporarily raise `resources.limits.memory` from `16Gi` to `24Gi` via Helm values.
3. Monitor pod restarts for 15 minutes before escalating.

## Why Revoked

During `warehouse-etl-sync-oom-137-2026-11-06`, horizontal scaling failed to relieve skewed merchant partitions and delayed rollback by 17 minutes. Current guidance requires immediate rollback of window/batch changes and verification of `spill_to_disk: true`.
