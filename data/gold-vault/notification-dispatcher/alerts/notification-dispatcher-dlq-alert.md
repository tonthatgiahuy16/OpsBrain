---
schema_version: 1
document_id: notification-dispatcher-dlq-alert
document_type: alert
title: "Alert: notif_dlq_depth_warning"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
service_refs: ["notification-dispatcher"]
source_system: "prometheus-alertmanager"
alert_rule_ref: "notif_dlq_depth_warning"
severity: warning
tags: ["alert", "dlq", "dead-letter-queue"]
---

## Summary
The `notif_dlq_depth_warning` rule warns when the dead-letter queue topic `notif.outbound.dlq.v1` accumulates messages faster than expected, indicating repeated delivery failures (`EXT_PROVIDER_TIMEOUT_504`, TLS errors, or malformed payloads) exhausting retry budgets.

## Trigger condition
- `sum(kafka_topic_partition_current_offset{topic="notif.outbound.dlq.v1"} - kafka_consumergroup_current_offset{topic="notif.outbound.dlq.v1"}) > 10000` for `10m`.

## Triage and mitigation
1. Sample recent dead-letter payloads using `dlq-inspect --topic notif.outbound.dlq.v1 --limit 20` to classify failure reasons (`504`, `4xx`, or TLS handshake errors).
2. Confirm upstream provider health and verify `notification-dispatcher-cb-triage-runbook` if circuit breakers are oscillating.
3. Once the root cause is resolved, replay messages in controlled batches (`dlq-replayer --rate 500/s`) to avoid re-triggering rate limits.
