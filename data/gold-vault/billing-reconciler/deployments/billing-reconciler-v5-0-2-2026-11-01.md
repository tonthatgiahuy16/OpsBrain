---
schema_version: 1
document_id: billing-reconciler-v5-0-2-2026-11-01
document_type: deployment
title: "Deploy billing-reconciler v5.0.2 to production"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
environment: production
release_version: "v5.0.2"
deployed_at: "2026-11-01T02:00:00+07:00"
tags:
  - deployment
  - migration
  - postgresql
---

## Summary

Production rollout of `billing-reconciler` `v5.0.2` during the low-traffic Sunday maintenance window. The release bundled a schema migration adding a `settlement_batch_ref` column with a default expression on `settlement_entries` and updated batch export queries.

## Change details

- Added migration `20261101_add_settlement_batch_ref.sql` via the automated Liquibase pre-deploy job.
- Updated `BatchExporter` to filter unbatched rows using the new `settlement_batch_ref` column.
- Did not include a `SET lock_timeout` guard in the migration script, relying on the deprecated `billing-reconciler-ddl-runbook-v1` procedure.

## Outcome

The deployment completed the binary rollout, but the bundled `ALTER TABLE` migration triggered an `ACCESS EXCLUSIVE` lock queue that caused incident `billing-reconciler-migration-lock-2026-11-01`.
