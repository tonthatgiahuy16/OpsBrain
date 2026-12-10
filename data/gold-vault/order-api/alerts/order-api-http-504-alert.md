---
schema_version: 1
document_id: order-api-http-504-alert
document_type: alert
title: Alert — order-api HTTP 504 Rate Critical
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
service_refs:
  - order-api
source_system: prometheus-alertmanager
alert_rule_ref: order_api_http_504_rate_critical
severity: critical
tags:
  - alert
  - critical
  - http-504
  - order-api
---

## Summary

Pages the `payments-platform` primary on-call engineer when the HTTP `504 Gateway Timeout` ratio on `order-api` exceeds `1.0%` over a 5-minute rolling window.

## Alert expression and thresholds

- **Source**: `prometheus-alertmanager`
- **Rule**: `order_api_http_504_rate_critical`
- **Condition**: `sum(rate(http_requests_total{service="order-api",status="504"}[5m])) / sum(rate(http_requests_total{service="order-api"}[5m])) > 0.01` for `3m`.
- **Associated error signatures**: `ORDER_DB_POOL_EXHAUSTED`, `GRPC_DEADLINE_EXCEEDED_504`.

## Recommended response

1. Acknowledge the page and open `order-api-504-triage-runbook`.
2. Check recent `order-api` deployments in the last 2 hours.
3. Correlate with `order_api_db_pool_utilization_warning` and `inventory-worker` RPC latency panels.
