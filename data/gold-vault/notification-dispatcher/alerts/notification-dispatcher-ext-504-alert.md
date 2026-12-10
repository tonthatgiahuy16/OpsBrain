---
schema_version: 1
document_id: notification-dispatcher-ext-504-alert
document_type: alert
title: "Alert: notif_external_provider_timeout_critical"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
service_refs: ["notification-dispatcher"]
source_system: "prometheus-alertmanager"
alert_rule_ref: "notif_external_provider_timeout_critical"
severity: critical
tags: ["alert", "ext-provider-timeout-504", "smtp", "push"]
---

## Summary
Fires when `notification-dispatcher` experiences sustained `EXT_PROVIDER_TIMEOUT_504` responses from any external SMTP or mobile push gateway, threatening worker pool saturation and Kafka lag.

## Trigger condition
- **Rule**: `notif_external_provider_timeout_critical`.
- `sum(rate(notif_provider_errors_total{code="EXT_PROVIDER_TIMEOUT_504"}[5m])) / sum(rate(notif_provider_requests_total[5m])) > 0.08` for `3m`.

## Triage and mitigation
1. Identify the affected provider label (`smtp-primary`, `smtp-secondary`, `apns`, or `fcm`) in Alertmanager annotations.
2. Check whether a recent deployment altered `provider_client.yaml` timeouts or `worker_concurrency`.
3. If the primary SMTP relay is degraded, enable secondary relay failover (`smtp_failover_enabled=true`) and monitor `notif_cb_state_transitions_total` for `CB_HALF_OPEN_THRASHING`.
