---
schema_version: 1
document_id: order-api-grpc-504-2026-11-08
document_type: incident
title: Sev2 HTTP 504 Spike from gRPC Deadline Propagation Failure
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
  - inventory-worker
started_at: "2026-11-08T15:40:00+07:00"
resolved_at: "2026-11-08T16:25:00+07:00"
tags:
  - incident
  - sev2
  - grpc
  - http-504
  - order-api
---

## Summary

On `2026-11-08`, between `15:40+07:00` and `16:25+07:00`, `order-api` suffered a Sev2 degradation with HTTP `504` error rates peaking at 11.4% on `POST /v1/orders/confirm`. The failure was caused by `GRPC_DEADLINE_EXCEEDED_504` timeouts triggered when `order-api` failed to propagate request deadlines to `inventory-worker`.

## Timeline

- `15:20+07:00`: `order-api` `v4.1.3` deployed with updated gRPC client wrapper.
- `15:40+07:00`: `inventory-worker` experienced brief row-lock contention on high-demand SKU inventory rows.
- `15:43+07:00`: `order-api` worker threads stalled waiting on `ReserveStockBatch` RPCs that lacked a bounded deadline, causing ingress HTTP `504` responses.
- `15:55+07:00`: `order_api_http_504_rate_critical` paged on-call; triage using `order-api-504-triage-runbook` isolated stalled goroutines/coroutines in `grpc.aio.Channel`.
- `16:10+07:00`: Applied dynamic config override `GRPC_CLIENT_DEADLINE_MS=800` and enabled circuit-breaker fallback.
- `16:25+07:00`: Stalled RPC backlog drained and p99 latency returned to 290 ms.

## Root cause

The `v4.1.3` gRPC wrapper initialized stubs with `timeout=None` when incoming HTTP `X-Request-Deadline` headers were absent, disabling deadline propagation to `inventory-worker`.

## Mitigation

- Enforced `GRPC_CLIENT_DEADLINE_MS=800` via runtime config.
- Drained stuck worker pods via rolling restart.
