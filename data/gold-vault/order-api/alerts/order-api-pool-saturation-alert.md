---
schema_version: 1
document_id: order-api-pool-saturation-alert
document_type: alert
title: Alert — order-api DB Connection Pool Saturation Warning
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
alert_rule_ref: order_api_db_pool_utilization_warning
severity: warning
tags:
  - alert
  - warning
  - pool-exhaustion
  - order-api
---

## Summary

Early-warning alert fired to `#payments-alerts` when `order-api` SQLAlchemy connection pool utilization exceeds `85%` of `pool_size + max_overflow` for 5 consecutive minutes.

## Alert expression and thresholds

- **Source**: `prometheus-alertmanager`
- **Rule**: `order_api_db_pool_utilization_warning`
- **Condition**: `avg_over_time(sqlalchemy_pool_checked_out{service="order-api"}[5m]) / avg_over_time(sqlalchemy_pool_capacity{service="order-api"}[5m]) > 0.85`.

## Recommended response

1. Inspect `db_pool_checkout_wait_seconds` p95 and `orders-pg-prod` active query durations.
2. Verify whether `ORDER_DB_POOL_EXHAUSTED` warnings have started appearing in pod logs.
3. Follow `order-api-504-triage-runbook` if utilization continues climbing toward 100% or HTTP `504` errors begin.
