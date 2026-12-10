---
schema_version: 1
document_id: "warehouse-etl-sync-schema-drift-2026-10-20"
document_type: "incident"
title: "Incident: Upstream Parquet/CDC Schema Drift Halts warehouse-etl-sync"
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
started_at: "2026-10-20T07:05:00+07:00"
resolved_at: "2026-10-20T08:30:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "incident"
  - "sev2"
  - "schema-drift"
---

## Summary

At `2026-10-20T07:05:00+07:00`, `warehouse-etl-sync` workers began failing ingestion batches with `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH` following the `v1.8.0` deployment. Warehouse fact tables fell behind by 85 minutes before dead-letter routing and schema alignment restored normal ingestion.

## Root cause

An upstream CDC/Parquet producer changed `net_exposure_amt` from `DECIMAL(18,4)` to `DOUBLE` without bumping the schema version. Under `v1.8.0` (`strict_schema_mode: true`), workers rejected every partition containing the drifted column instead of routing malformed records to quarantine.

## Timeline

- `06:30+07:00`: `v1.8.0` deployed to `warehouse-etl-sync` production.
- `07:05+07:00`: First `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH` errors logged on `risk_exposure_hourly` partitions; consumer lag began climbing.
- `07:22+07:00`: On-call engineer paged; `sev2` declared.
- `07:48+07:00`: Enabled quarantine DLQ routing for drifted partitions and applied temporary explicit cast override in staging config.
- `08:30+07:00`: Backlog drained and consumer lag returned below SLA; incident resolved.

## Mitigation

- Routed incompatible Parquet files to the `dlq-schema-drift` bucket to unblock healthy partitions.
- Coordinated with the upstream producer team to revert `net_exposure_amt` to `DECIMAL(18,4)` and replayed quarantined batches using the drift recovery procedure.
