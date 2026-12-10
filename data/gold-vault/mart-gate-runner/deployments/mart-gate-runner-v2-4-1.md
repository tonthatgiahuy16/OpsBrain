---
schema_version: 1
document_id: mart-gate-runner-v2-4-1-2026-11-12
document_type: deployment
title: Mart Gate Runner v2.4.1 SQL Gate Optimization Rollout
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
tags:
  - deployment
  - postgresql
  - sql-optimization
service_refs:
  - mart-gate-runner
environment: production
release_version: v2.4.1
deployed_at: 2026-11-12T08:15:00+07:00
---

# Mart Gate Runner v2.4.1 SQL Gate Optimization Rollout

## Summary

Release v2.4.1 of mart-gate-runner was deployed to production at `2026-11-12T08:15:00+07:00` to rewrite semantic-layer and staging-classification reconciliation queries for lower scan overhead.

## Changes included

- Refactored full-table join predicates across 13 read-only mart reconciliation gates.
- Retained the existing 1500-second suite timeout (`SQL_GATE_TIMEOUT_EXCEEDED`) without altering connection pool sizing.

## Verification notes

- Post-deploy synthetic smoke checks passed on empty staging partitions before the first full production mart run at `09:02+07:00`.
