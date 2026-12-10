---
schema_version: 1
document_id: notification-dispatcher-dlq-2026-11-29
document_type: incident
title: "Incident: Dead-Letter Queue Overflow on notif.outbound.dlq.v1"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
severity: sev3
incident_status: resolved
affected_service_refs: ["notification-dispatcher"]
started_at: "2026-11-29T08:00:00+07:00"
resolved_at: "2026-11-29T08:45:00+07:00"
tags: ["incident", "dlq", "dead-letter-queue", "overflow"]
---

## Summary
On `2026-11-29` at `08:00+07:00`, `notif_dlq_depth_warning` fired after `notif.outbound.dlq.v1` exceeded `25,000` unconsumed messages within 20 minutes. Transactional password-reset and receipt emails were delayed for a subset of EU tenants.

## Root cause
An unannounced TLS certificate rotation on a regional SMTP relay caused `EXT_PROVIDER_TIMEOUT_504` and handshake failures. Because the circuit breaker was tuned conservatively after the `2026-11-17` incident, failed messages exhausted their 5 retry attempts rapidly and were routed to the DLQ without triggering an automatic secondary-relay failover.

## Mitigation
- Updated the CA trust bundle in `notification-dispatcher` secret store and restarted pods in rolling batches.
- Triggered the DLQ replay job (`dlq-replayer --topic notif.outbound.dlq.v1 --rate 500/s`) at `08:22+07:00`.
- Confirmed DLQ depth returned below `100` messages by `08:45+07:00`.
