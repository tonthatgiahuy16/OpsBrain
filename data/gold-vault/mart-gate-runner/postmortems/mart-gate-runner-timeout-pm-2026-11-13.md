---
schema_version: 1
document_id: mart-gate-runner-timeout-pm-2026-11-13
document_type: postmortem
title: "Postmortem: Orphaned PostgreSQL Backend Blocking Mart Reconciliation Gates"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: restricted
allowed_users:
  - oncall-lead-01
  - staff-db-02
allowed_teams:
  - incident-response
  - risk-platform
allowed_roles:
  - incident-commander
  - staff-engineer
tags:
  - postmortem
  - postgresql
  - lock-contention
  - observability
incident_refs:
  - mart-gate-runner-timeout-2026-11-12
contributing_service_refs:
  - mart-gate-runner
---

# Postmortem: Orphaned PostgreSQL Backend Blocking Mart Reconciliation Gates

## Summary

On 2026-11-12, mart-gate-runner breached its 1500-second execution budget (`sev2`) because an orphaned PostgreSQL backend blocked the mart gate. Terminating the stalled backend restored full-suite completion to 887.4 seconds.

## Root cause

Because the failure occurred immediately after v2.4.1, responders initially suspected a query-plan regression. Database session inspection later confirmed that an orphaned backend held the blocking lock, though why the session became orphaned remains undetermined.

## Lessons learned

- Always inspect PostgreSQL session and lock state before attributing a batch timeout to a recent SQL rewrite.
- Single-run timing after mitigation (887.4 seconds) reflects one local recovery window and should not be treated as a guaranteed SLA baseline without multi-run median comparisons.

## Action items

- Persist `run_id`, `gate_name`, start/end timestamps, and PostgreSQL backend session identifiers in structured gate execution logs.
- Deprecate the legacy rollback-first runbook and publish a session-triage runbook for mart-gate-runner.
