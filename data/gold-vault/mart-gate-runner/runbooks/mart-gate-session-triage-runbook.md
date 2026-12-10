---
schema_version: 1
document_id: mart-gate-session-triage-runbook
document_type: runbook
title: "Active Runbook: Triage Orphaned PostgreSQL Sessions During Gate Timeouts"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: 2026-11-13T00:00:00+07:00
tags:
  - runbook
  - postgresql
  - pg-stat-activity
  - diagnosis
service_refs:
  - mart-gate-runner
runbook_kind: diagnosis
---

# Active Runbook: Triage Orphaned PostgreSQL Sessions During Gate Timeouts

## Preconditions

- mart-gate-runner exceeds the 1500-second suite threshold (`SQL_GATE_TIMEOUT_EXCEEDED`).
- Operator has read-only diagnostics access to `pg_stat_activity` and `pg_locks`, and privileged approval before terminating any backend.

## Diagnosis steps

- Query `pg_stat_activity` and `pg_locks` on the analytical PostgreSQL instance to check for idle in transaction or orphaned backends holding locks on mart tables.
- Compare the blocked gate's `wait_event_type` against historical run durations before assuming a SQL plan regression.

## Mitigation

- Do not immediately roll back a recent mart-gate-runner release or raise `gate_suite_timeout_seconds` to 3600 before ruling out lock contention.
- Once an orphaned blocking backend is confirmed, terminate it via `pg_terminate_backend(<pid>)` and re-run the 13-gate suite.
