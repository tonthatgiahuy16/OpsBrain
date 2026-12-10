---
schema_version: 1
document_id: "warehouse-etl-sync-drift-recovery-runbook"
document_type: "runbook"
title: "Runbook: Recovering warehouse-etl-sync from Upstream Schema Drift"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
runbook_kind: "recovery"
effective_from: "2026-10-21T00:00:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "runbook"
  - "schema-drift"
  - "recovery"
---

## Summary

Standard recovery procedure for `warehouse-etl-sync` when upstream Parquet or CDC producers trigger `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH`. Designed to isolate incompatible partitions in `dlq-schema-drift` without halting healthy ingestion streams.

## Preconditions

- Logs show `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH` with the offending topic/partition and column fingerprint.
- `warehouse-etl-sync` consumer lag is rising on one or more `risk_exposure_*` topics.
- Operator has write access to `risk-platform` runtime feature flags and DLQ replay tooling.

## Mitigation

1. **Isolate drifted partitions**: Set `dlq_on_schema_mismatch: true` in the `warehouse-etl-sync` runtime config so incompatible files route to `dlq-schema-drift` instead of blocking the worker queue.
2. **Identify upstream change**: Compare the logged Parquet/Avro schema fingerprint against the schema registry to pinpoint the changed column and producer version.
3. **Coordinate fix**: Notify the upstream producer owner to either revert the physical type change or register an explicit backward-compatible cast rule.

## Recovery and Replay

1. Once the producer schema is aligned or a cast override is deployed, verify zero new `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH` errors for 10 minutes.
2. Trigger `etl-dlq-replay --bucket dlq-schema-drift --since <incident_start>` in throttled mode (`--max-concurrency 4`).
3. Confirm warehouse row counts match upstream CDC watermarks before closing the incident.
