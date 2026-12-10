---
schema_version: 1
document_id: fraud-scoring-engine-504-alert
document_type: alert
title: "Alert: fraud-scoring-engine gRPC 504 Deadline Exceeded Critical"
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
alert_rule_ref: "fraud_scoring_grpc_504_critical"
severity: critical
tags:
  - alert
  - critical
  - grpc-504
  - fraud-scoring-engine
---

## Summary

Fires when `fraud-scoring-engine` gRPC `DEADLINE_EXCEEDED` (HTTP-mapped 504) error rate exceeds `1.5%` over a 3-minute rolling window.

## Alert condition

- **Rule**: `fraud_scoring_grpc_504_critical`
- **Source**: `prometheus-alertmanager`
- **Threshold**: `rate(grpc_server_handled_total{service="fraud-scoring-engine",grpc_code="DeadlineExceeded"}[3m]) / rate(grpc_server_handled_total{service="fraud-scoring-engine"}[3m]) > 0.015`

## Triage guidance

- Note that `auth-gateway` and `order-api` may emit overlapping 504 alerts when `fraud-scoring-engine` stalls. Check `fraud-scoring-engine` pod CPU, `redis-feature-store` hit ratio, and model-reload lock wait metrics first.
- Follow `fraud-scoring-engine-stampede-runbook` if correlated with `fraud_feature_redis_miss_warning`.
