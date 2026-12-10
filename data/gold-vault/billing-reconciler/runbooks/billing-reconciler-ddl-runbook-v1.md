---
schema_version: 1
document_id: billing-reconciler-ddl-runbook-v1
document_type: runbook
title: "Billing Reconciler DDL Migration Runbook (v1 - Deprecated)"
document_status: deprecated
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
runbook_kind: maintenance
effective_from: "2026-05-01T00:00:00+07:00"
effective_until: "2026-11-02T00:00:00+07:00"
tags:
  - runbook
  - ddl
  - postgresql
  - deprecated
---

## Summary

Legacy maintenance procedure for running schema migrations against the `billing_ledger` PostgreSQL database. **Deprecated on 2026-11-02** following incident `billing-reconciler-migration-lock-2026-11-01` because it lacked `lock_timeout` guards and replica-routing checks.

## Preconditions

- Confirm deployment window is scheduled during Sunday `02:00-04:00+07:00`.
- Verify Liquibase migration checksums match the release artifact.

## Procedure (deprecated)

1. Run `liquibase update` directly from the pre-deploy job against the primary writer endpoint.
2. Monitor application error rates for 10 minutes after migration completion.
3. If `ALTER TABLE` hangs, escalate to the database on-call engineer to inspect `pg_locks`.
