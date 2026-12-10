---
schema_version: 1
document_id: mart-gate-timeout-rollback-runbook-v1
document_type: runbook
title: "Legacy Runbook: Immediate Rollback on Gate Timeout"
document_status: deprecated
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: 2026-08-01T00:00:00+07:00
effective_until: 2026-11-13T00:00:00+07:00
tags:
  - runbook
  - deprecated
  - rollback
  - timeout
service_refs:
  - mart-gate-runner
runbook_kind: mitigation
---

# Legacy Runbook: Immediate Rollback on Gate Timeout

## Preconditions

- mart-gate-runner has emitted `SQL_GATE_TIMEOUT_EXCEEDED` after a recent SQL release.
- Superseded on `2026-11-13T00:00:00+07:00` by `mart-gate-session-triage-runbook`.

## Mitigation

- Immediately roll back the latest mart-gate-runner SQL optimization release without inspecting database locks.
- Temporarily increase `gate_suite_timeout_seconds` to 3600 and re-trigger the batch job.
