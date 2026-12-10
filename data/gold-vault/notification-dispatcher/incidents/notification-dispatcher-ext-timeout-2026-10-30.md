---
schema_version: 1
document_id: notification-dispatcher-ext-timeout-2026-10-30
document_type: incident
title: "Incident: External SMTP and Push Provider Timeout Spike (EXT_PROVIDER_TIMEOUT_504)"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs: ["notification-dispatcher"]
started_at: "2026-10-30T11:20:00+07:00"
resolved_at: "2026-10-30T12:15:00+07:00"
tags: ["incident", "ext-provider-timeout-504", "smtp", "push"]
---

## Summary
Between `11:20` and `12:15+07:00` on `2026-10-30`, `notification-dispatcher` experienced a sharp spike in `EXT_PROVIDER_TIMEOUT_504` errors across both SMTP and mobile push channels. Delivery latency p99 rose from `420ms` to `15.4s`, and Kafka consumer lag on `notif.outbound.v1` peaked at `142,000` messages.

## Root cause
Following the `v2.7.0` deployment (`15s` read timeout and `64` concurrent workers per pod), an upstream latency spike at the primary SMTP relay caused worker goroutines to block for the full `15s` timeout window. Connection pools saturated, delaying healthy push notification dispatches that shared the same worker pool.

## Mitigation
- Reduced `provider_client.yaml` read timeout back to `4s` via emergency config hot-reload at `11:48+07:00`.
- Shifted non-urgent marketing digest traffic to the secondary SMTP relay and paused low-priority batch jobs.
- Scaled `notification-dispatcher` replicas from `12` to `20` temporarily to drain the accumulated Kafka backlog by `12:15+07:00`.
