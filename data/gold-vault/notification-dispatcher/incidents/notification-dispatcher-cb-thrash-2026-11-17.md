---
schema_version: 1
document_id: notification-dispatcher-cb-thrash-2026-11-17
document_type: incident
title: "Incident: Circuit Breaker Half-Open Thrashing (CB_HALF_OPEN_THRASHING)"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs: ["notification-dispatcher"]
started_at: "2026-11-17T13:45:00+07:00"
resolved_at: "2026-11-17T14:30:00+07:00"
tags: ["incident", "cb-half-open-thrashing", "circuit-breaker"]
---

## Summary
At `13:45+07:00` on `2026-11-17`, 15 minutes after `v2.7.2` rolled out, `notification-dispatcher` entered rapid `OPEN` <-> `HALF_OPEN` state oscillation (`CB_HALF_OPEN_THRASHING`). Roughly `38%` of outbound push and SMTP requests failed immediately with circuit-open errors while the remaining probes overwhelmed the recovering upstream gateway.

## Root cause
`v2.7.2` configured `half_open_max_probes: 25` with `success_threshold: 1` and a `5s` cooldown. A single fast health-check or cached `200 OK` response prematurely closed the breaker, releasing full queued traffic into a degraded provider, which immediately tripped the breaker back to `OPEN` and repeated every 5 seconds.

## Mitigation
- Rolled back `notification-dispatcher` from `v2.7.2` to `v2.7.1` at `14:08+07:00`.
- Manually forced the Redis circuit-breaker key `cb:smtp-primary:state` to `OPEN` for `60s` to let upstream connection queues drain cleanly.
- Verified error rates and breaker state transitions stabilized by `14:30+07:00`.
