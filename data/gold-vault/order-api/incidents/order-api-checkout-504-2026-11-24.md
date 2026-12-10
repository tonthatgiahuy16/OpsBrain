---
schema_version: 1
document_id: order-api-checkout-504-2026-11-24
document_type: incident
title: Sev2 Checkout Latency Spike and HTTP 504 Timeouts
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs:
  - order-api
started_at: "2026-11-24T10:35:00+07:00"
resolved_at: "2026-11-24T11:15:00+07:00"
tags:
  - incident
  - sev2
  - checkout
  - latency
  - http-504
---

## Summary

On `2026-11-24` from `10:35+07:00` to `11:15+07:00`, `order-api` experienced a sharp checkout p99 latency spike (from 310 ms to 14.8 s), resulting in HTTP `504` gateway timeouts for approximately 7.8% of checkout requests following the `v4.2.0` deployment.

## Timeline

- `10:10+07:00`: `order-api` `v4.2.0` deployed to production.
- `10:35+07:00`: Flash-sale traffic ramped to 2.4x baseline; `order_api_db_pool_utilization_warning` fired at 85% pool usage.
- `10:42+07:00`: `order_api_http_504_rate_critical` triggered as `TaxBreakdownQuery` sequential scans held DB connections for 8–15 seconds per request.
- `10:54+07:00`: On-call identified `checkout.tax_compute` spans dominating trace waterfalls and `ORDER_DB_POOL_EXHAUSTED` warnings in logs.
- `11:02+07:00`: Disabled `ENABLE_SYNC_TAX_BREAKDOWN` feature flag, bypassing the unindexed query.
- `11:15+07:00`: DB CPU and connection pool utilization normalized; `504` errors ceased.

## Root cause

`TaxBreakdownQuery` in `v4.2.0` filtered `merchant_tax_rules` by `(region_code, category_id, effective_date)` without a composite index, causing full table scans under concurrent checkout load and secondary DB pool saturation.

## Mitigation

- Disabled `ENABLE_SYNC_TAX_BREAKDOWN` in production.
- Added composite index `idx_merchant_tax_rules_region_cat_date` in follow-up migration before re-enabling the feature.
