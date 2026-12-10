---
schema_version: 1
document_id: auth-gateway-redis-miss-alert
document_type: alert
title: "Alert: Elevated Redis Session Cache Miss Ratio on auth-gateway"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
source_system: "prometheus-alertmanager"
alert_rule_ref: "auth_gateway_redis_session_miss_ratio_warn"
severity: warning
tags:
  - auth-gateway
  - alert
  - redis
  - warning
---

## Summary

Warns when the Redis session cache miss ratio on `auth-gateway` exceeds 15% over a 5-minute window, indicating potential cache keyspace mismatch, Redis eviction, or `REDIS_SESSION_MISS_SURGE` conditions.

## Trigger condition

- **Rule**: `auth_gateway_redis_session_miss_ratio_warn`
- **Expression**: `sum(rate(auth_gateway_redis_session_misses_total[5m])) / sum(rate(auth_gateway_redis_session_lookups_total[5m])) > 0.15`
- **For**: `5m`

## Triage guidance

Follow `auth-gateway-session-triage-runbook` to correlate miss spikes with recent deployments, key prefix changes, or Redis memory evictions.
