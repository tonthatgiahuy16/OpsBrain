---
schema_version: 1
document_id: notification-dispatcher-cb-triage-runbook
document_type: runbook
title: "Runbook: Diagnosing Circuit Breaker Half-Open Thrashing"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
effective_from: "2026-11-18T00:00:00+07:00"
service_refs: ["notification-dispatcher"]
runbook_kind: diagnosis
tags: ["runbook", "circuit-breaker", "diagnosis", "cb-half-open-thrashing"]
---

## Summary
Diagnostic procedure for identifying and isolating `CB_HALF_OPEN_THRASHING` in `notification-dispatcher` without prematurely forcing the breaker closed.

## Preconditions
- Access to Grafana (`Platform / Notification Dispatcher` dashboard) and Prometheus metrics.
- Read-only `kubectl` access to the `platform-prod` namespace.

## Diagnosis steps
1. **Check state transition rate**: Query `rate(notif_cb_state_transitions_total{state="half_open"}[5m])`. Values above `0.2/s` per provider indicate thrashing.
2. **Correlate with upstream latency**: Inspect `notif_provider_request_duration_seconds_bucket` and `EXT_PROVIDER_TIMEOUT_504` counts to determine whether the external gateway is still degraded.
3. **Inspect active breaker config**: Check `circuit_breaker.yaml` in the deployed ConfigMap; verify `success_threshold >= 5` and `open_cooldown_seconds >= 20`.
4. **Verify DLQ impact**: Check `notif.outbound.dlq.v1` consumer lag to ensure rejected messages are not exhausting retries prematurely.

## Escalation
- If thrashing persists after a recent deployment, roll back to the previous known-good release and hold the breaker in `OPEN` via feature flag `cb_force_open_<provider>=true` until upstream health stabilizes.
