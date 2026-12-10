---
schema_version: 1
document_id: "warehouse-etl-sync-v1-8-0-2026-10-20"
document_type: "deployment"
title: "Deployment: warehouse-etl-sync v1.8.0 (production)"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
environment: "production"
release_version: "v1.8.0"
deployed_at: "2026-10-20T06:30:00+07:00"
tags:
  - "warehouse-etl-sync"
  - "deployment"
  - "v1.8.0"
  - "schema-validation"
---

## Summary

Production rollout of `warehouse-etl-sync` release `v1.8.0` at `2026-10-20T06:30:00+07:00`. This release introduced strict Parquet and CDC column-type enforcement in the ingestion deserializer to catch silent precision loss before warehouse staging.

## Changes Included

- Enabled strict Arrow-to-Parquet physical type matching (`strict_schema_mode: true`) across all `risk_exposure_*` topics.
- Replaced implicit `INT64 -> DECIMAL(18,4)` widening casts with explicit `SCHEMA_DRIFT_COLUMN_TYPE_MISMATCH` fast-fail errors.
- Added per-partition schema fingerprint logging to `warehouse-etl-sync` structured logs.

## Rollout Outcome

Canary pods passed synthetic replay checks, but 35 minutes after full production promotion an upstream ledger producer emitted an unannounced `DOUBLE` column in place of `DECIMAL(18,4)`, triggering `warehouse-etl-sync-schema-drift-2026-10-20`.
