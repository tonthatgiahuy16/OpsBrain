---
schema_version: 1
document_id: mart-gate-runner
document_type: service
title: Mart Reconciliation Gate Runner Service
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
tags:
  - postgresql
  - reconciliation
  - batch-gates
  - risk-platform
criticality: high
---

# Mart Reconciliation Gate Runner Service

## Summary

mart-gate-runner is a batch validation service owned by risk-platform that executes 13 full-table, read-only reconciliation gates against the analytical PostgreSQL mart after scheduled ETL loads. Service criticality is classified as high.

## Architecture and dependencies

- Connects to the primary analytical PostgreSQL instance over a dedicated read-only batch role.
- Executes all 13 reconciliation gates sequentially under a default `gate_suite_timeout_seconds` budget of 1500.
- Emits suite duration, per-gate pass/fail counts, and error codes to Prometheus.

## Operational boundaries

- Gate execution is sensitive to table-level lock contention and long-lived orphaned database sessions on mart tables.
- The service does not automatically terminate blocking PostgreSQL backends; manual operator intervention is required during lock stalls.
