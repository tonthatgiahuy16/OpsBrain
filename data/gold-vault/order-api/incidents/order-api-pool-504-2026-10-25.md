---
schema_version: 1
document_id: order-api-pool-504-2026-10-25
document_type: incident
title: Sev1 HTTP 504 Outage from DB Connection Pool Exhaustion
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
severity: sev1
incident_status: resolved
affected_service_refs:
  - order-api
started_at: "2026-10-25T13:18:00+07:00"
resolved_at: "2026-10-25T14:12:00+07:00"
tags:
  - incident
  - sev1
  - http-504
  - pool-exhaustion
  - order-api
---

## Summary

Between `13:18+07:00` and `14:12+07:00` on `2026-10-25`, `order-api` experienced a Sev1 outage where 42% of checkout requests failed with HTTP `504 Gateway Timeout` at the ingress load balancer. Logs recorded widespread `ORDER_DB_POOL_EXHAUSTED` errors across all production pods.

## Timeline

- `13:00+07:00`: `order-api` `v4.1.0` deployed to production.
- `13:18+07:00`: `order_api_http_504_rate_critical` and `order_api_db_pool_utilization_warning` alerts fired simultaneously as active DB connections hit 100% of `pool_size + max_overflow`.
- `13:26+07:00`: On-call engineer initially attempted horizontal pod scaling, which failed to relieve DB pressure because `orders-pg-prod` `max_connections` saturated.
- `13:42+07:00`: Incident commander correlated `ORDER_DB_POOL_EXHAUSTED` with `v4.1.0` middleware holding DB sessions open during external `auth-gateway` and `inventory-worker` RPCs.
- `13:58+07:00`: Initiated rollback to `v4.0.9`.
- `14:12+07:00`: HTTP `504` rate returned below 0.02% and DB pool utilization stabilized at 34%.

## Root cause

`v4.1.0` moved `CheckoutSessionMiddleware` session acquisition ahead of synchronous network calls (`auth-gateway` and `inventory-worker`), keeping SQLAlchemy connections checked out for the entire request duration instead of only during DB read/write phases.

## Mitigation

- Rolled back `order-api` to `v4.0.9`.
- Terminated idle-in-transaction connections on `orders-pg-prod` exceeding 15 seconds.
- Deprecated the legacy pool-bump runbook (`order-api-pool-bump-runbook-v1`) in favor of `order-api-504-triage-runbook`.
