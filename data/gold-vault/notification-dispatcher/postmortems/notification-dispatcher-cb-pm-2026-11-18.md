---
schema_version: 1
document_id: notification-dispatcher-cb-pm-2026-11-18
document_type: postmortem
title: "Postmortem: Circuit Breaker Half-Open Thrashing (2026-11-17)"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: restricted
allowed_users: ["platform-lead-01", "oncall-lead-01"]
allowed_teams: ["platform-engineering", "incident-response"]
allowed_roles: ["staff-engineer", "incident-commander"]
incident_refs: ["notification-dispatcher-cb-thrash-2026-11-17"]
contributing_service_refs: ["notification-dispatcher"]
tags: ["postmortem", "cb-half-open-thrashing", "circuit-breaker"]
---

## Summary
On `2026-11-17`, `notification-dispatcher` suffered a 45-minute `sev2` degradation (`CB_HALF_OPEN_THRASHING`) immediately following the `v2.7.2` release. Approximately `38%` of outbound notifications were rejected or delayed during the incident window.

## Root cause
- `v2.7.2` lowered `success_threshold` to `1` while raising `half_open_max_probes` to `25` and shortening `open_cooldown_seconds` to `5s`.
- When the upstream push gateway experienced transient latency, a single probe succeeded and immediately transitioned the breaker from `HALF_OPEN` to `CLOSED`, unleashing queued traffic and re-tripping the breaker.
- No automated validation existed in CI to reject circuit-breaker configurations where `success_threshold < 3` or `half_open_max_probes > 10`.

## Remediation and action items
- **Completed**: Rolled back to `v2.7.1`, deprecated the legacy manual-reset runbook (`notification-dispatcher-cb-legacy-runbook`), and published `notification-dispatcher-cb-triage-runbook`.
- **Completed**: Added schema bounds in `circuit_breaker.yaml` validation (`min_success_threshold: 5`, `max_half_open_probes: 5`, `min_open_cooldown_seconds: 20`).
- **Follow-up**: Isolate SMTP and mobile push worker pools so provider-specific breaker trips do not starve unrelated channels.
