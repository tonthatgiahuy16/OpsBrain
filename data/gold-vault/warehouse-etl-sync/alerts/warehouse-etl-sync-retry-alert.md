---
schema_version: 1
document_id: "warehouse-etl-sync-retry-alert"
document_type: "alert"
title: "Alert: etl_warehouse_retry_rate_warning"
document_status: "active"
review_state: "approved"
owner_team: "risk-platform"
provenance_type: "synthetic"
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: "organization"
service_refs:
  - "warehouse-etl-sync"
source_system: "prometheus-alertmanager"
alert_rule_ref: "etl_warehouse_retry_rate_warning"
severity: "warning"
tags:
  - "warehouse-etl-sync"
  - "alert"
  - "retry-storm"
  - "prometheus"
---

## Summary

Warning alert routed through `prometheus-alertmanager` when `warehouse-etl-sync` sink writers experience elevated `HTTP 429` or `503` retry ratios, serving as an early indicator of `RETRY_STORM_WAREHOUSE_429`.

## Trigger Condition

- **Metric**: `sum(rate(etl_warehouse_sink_retries_total{service="warehouse-etl-sync", status=~"429|503"}[3m])) / sum(rate(etl_warehouse_sink_requests_total{service="warehouse-etl-sync"}[3m])) > 0.25`
- **For**: `3m`
- **Severity**: `warning`

## Triage Steps

1. Inspect `etl_warehouse_sink_retries_total` broken down by `status` and `release_version` to determine whether a recent deployment altered backoff or jitter settings.
2. Verify that `backoff_multiplier >= 2.0` and `max_jitter_ms > 0` are active in the running sink config.
3. If `HTTP 429` share exceeds 40% and continues climbing, set `pause_egress: true` to shed load before the shared warehouse gateway saturates.
