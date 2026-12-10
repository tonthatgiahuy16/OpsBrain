---
schema_version: 1
document_id: mart-gate-runner-timeout-2026-11-12
document_type: incident
title: Full Reconciliation Gate Run Exceeded 1500s Timeout
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
tags:
  - incident
  - postgresql
  - timeout
  - orphaned-session
severity: sev2
incident_status: resolved
affected_service_refs:
  - mart-gate-runner
started_at: 2026-11-12T09:02:00+07:00
resolved_at: 2026-11-12T09:44:00+07:00
---

# Full Reconciliation Gate Run Exceeded 1500s Timeout

## Summary

At `2026-11-12T09:02:00+07:00`, the first production run of mart-gate-runner following release v2.4.1 failed after exceeding its 1500-second threshold and emitted error code `SQL_GATE_TIMEOUT_EXCEEDED` (severity `sev2`).

## Root cause

An orphaned PostgreSQL backend session was holding a lock on the target mart gate table, stalling the reconciliation suite until the suite timeout fired. The timeout was caused by local session contention rather than a SQL plan regression in v2.4.1.

## Mitigation

Operators inspected active database sessions, identified the orphaned backend holding the mart lock, and terminated it manually. Immediately afterward, the full 13-gate suite completed in 887.4 seconds.

## Unknowns and scope limits

- The originating client, exact PostgreSQL backend PID, and full lock-wait graph of the orphaned session were not recorded during triage.
