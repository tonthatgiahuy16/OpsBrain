---
schema_version: 1
document_id: order-api-grpc-pm-2026-11-09
document_type: postmortem
title: Postmortem — Sev2 gRPC Deadline Propagation Failure (2026-11-08)
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
incident_refs:
  - order-api-grpc-504-2026-11-08
contributing_service_refs:
  - order-api
  - inventory-worker
tags:
  - postmortem
  - sev2
  - grpc
  - http-504
  - order-api
---

## Summary

On `2026-11-08`, `order-api` experienced a 45-minute Sev2 outage (`order-api-grpc-504-2026-11-08`) with an 11.4% HTTP `504` error rate on checkout confirmation. Missing gRPC deadline propagation in `v4.1.3` allowed stalled `inventory-worker` calls to consume all HTTP worker capacity.

## Root cause

The upgraded `grpcio` client wrapper in `v4.1.3` defaulted `timeout=None` whenever the incoming HTTP request lacked an explicit `X-Request-Deadline` header. During transient row-lock contention in `inventory-worker`, `ReserveStockBatch` RPCs hung past the 30-second ingress gateway timeout, emitting `GRPC_DEADLINE_EXCEEDED_504` at the edge without cancelling upstream work.

## What went well

- `order_api_http_504_rate_critical` fired within 15 minutes of onset.
- `order-api-504-triage-runbook` enabled rapid isolation of stalled gRPC coroutines versus DB pool contention.

## Action items

- Enforce a mandatory default `GRPC_CLIENT_DEADLINE_MS=800` fallback in the gRPC client factory (`v4.1.4`).
- Add chaos-engineering latency injection (2s delay on `inventory-worker`) to pre-production integration tests.
- Propagate `grpc-timeout` from HTTP gateway remaining budget when `X-Request-Deadline` is present.
