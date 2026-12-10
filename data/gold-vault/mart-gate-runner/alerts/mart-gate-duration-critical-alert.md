---
schema_version: 1
document_id: mart-gate-duration-critical-alert
document_type: alert
title: "Alert: Mart Reconciliation Gate Suite Exceeding 1500s Threshold"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
tags:
  - alert
  - prometheus
  - timeout
  - reconciliation
service_refs:
  - mart-gate-runner
source_system: prometheus-alertmanager
alert_rule_ref: mart_gate_suite_duration_seconds_critical
severity: critical
---

# Alert: Mart Reconciliation Gate Suite Exceeding 1500s Threshold

## Summary

Fires with `critical` severity from `prometheus-alertmanager` when rule `mart_gate_suite_duration_seconds_critical` detects that `mart-gate-runner` has run longer than 1500 seconds without completing all 13 reconciliation gates.

## Triage guidance

- Correlate the firing alert with recent deployments of `mart-gate-runner` and follow `mart-gate-session-triage-runbook` to check for PostgreSQL lock contention before initiating a rollback.
