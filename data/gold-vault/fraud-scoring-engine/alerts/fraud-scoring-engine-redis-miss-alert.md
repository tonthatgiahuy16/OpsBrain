---
schema_version: 1
document_id: fraud-scoring-engine-redis-miss-alert
document_type: alert
title: "Alert: fraud-scoring-engine Feature-Store Redis Miss Ratio Warning"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - fraud-scoring-engine
source_system: "prometheus-alertmanager"
alert_rule_ref: "fraud_feature_redis_miss_warning"
severity: warning
tags:
  - alert
  - warning
  - redis
  - feature-store
  - fraud-scoring-engine
---

## Summary

Fires when the `redis-feature-store` cache miss ratio for `fraud-scoring-engine` exceeds `10%` for 5 consecutive minutes, indicating an impending cache stampede (`REDIS_FEATURE_STAMPEDE`) or key-prefix mismatch.

## Alert condition

- **Rule**: `fraud_feature_redis_miss_warning`
- **Source**: `prometheus-alertmanager`
- **Threshold**: `sum(rate(feature_store_redis_misses_total{service="fraud-scoring-engine"}[5m])) / sum(rate(feature_store_redis_requests_total{service="fraud-scoring-engine"}[5m])) > 0.10`

## Triage guidance

- Distinguish from `auth-gateway` session Redis misses by verifying key namespace (`fs:v3:vel:*`) and analytical fallback QPS.
- If miss ratio continues climbing toward `30%` or `fraud_scoring_grpc_504_critical` triggers, execute `fraud-scoring-engine-stampede-runbook` immediately.
