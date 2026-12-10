---
schema_version: 1
document_id: notification-dispatcher-ext-pm-2026-10-31
document_type: postmortem
title: "Postmortem: External Provider Timeout Spike (2026-10-30)"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
incident_refs: ["notification-dispatcher-ext-timeout-2026-10-30"]
contributing_service_refs: ["notification-dispatcher"]
tags: ["postmortem", "ext-provider-timeout-504", "smtp"]
---

## Summary
On `2026-10-30`, `notification-dispatcher` experienced a 55-minute `sev2` incident caused by `EXT_PROVIDER_TIMEOUT_504` responses from the primary SMTP relay, compounded by the `15s` client timeout introduced in `v2.7.0`.

## Root cause
- `v2.7.0` increased both `worker_concurrency` (`64`) and external read timeout (`15s`) without separating transactional alerts from bulk digest traffic.
- When `smtp-relay-eu.provider.example` slowed down, all `64` worker slots per pod blocked on socket reads, causing head-of-line blocking for mobile push notifications and rapid Kafka consumer lag growth.

## Remediation and action items
- **Completed**: Reverted read timeout to `4s` and added `notif_external_provider_timeout_critical` alerting (`notification-dispatcher-ext-504-alert`).
- **Completed**: Routed bulk digest notifications to a dedicated low-priority Kafka topic (`notif.digest.v1`).
- **Follow-up**: Implement automatic failover to the secondary SMTP relay when `EXT_PROVIDER_TIMEOUT_504` exceeds `5%` over a 2-minute window.
