---
schema_version: 1
document_id: order-api
document_type: service
title: Order API Service Overview
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
criticality: critical
dependency_refs:
  - auth-gateway
  - inventory-worker
tags:
  - order-api
  - checkout
  - payments
  - postgres
  - grpc
---

## Summary

`order-api` is the tier-0 HTTP and gRPC edge service responsible for order creation, cart-to-order promotion, idempotent payment capture orchestration, and checkout state transitions. It sits behind the public API gateway and communicates synchronously with `auth-gateway` for token validation and `inventory-worker` for stock reservation.

## Architecture and runtime profile

- **Runtime**: Python/FastAPI with SQLAlchemy async engine (`asyncpg`) and Hikari-compatible connection pool sizing semantics (`pool_size=20`, `max_overflow=10`, `pool_timeout=5s`).
- **Downstream dependencies**:
  - `auth-gateway`: JWT introspection and session verification (p99 budget: 15 ms).
  - `inventory-worker`: gRPC `ReserveStock` and `ReleaseStock` calls (configured default deadline: 800 ms).
  - Primary PostgreSQL cluster (`orders-pg-prod`): transactional order ledger and outbox table.
- **SLO targets**: 99.95% availability, p99 checkout latency under 450 ms, HTTP `504` gateway timeout rate below 0.05%.

## Known failure modes

- **Connection pool exhaustion (`ORDER_DB_POOL_EXHAUSTED`)**: Long-running transactions or unclosed sessions under burst traffic exhaust `pool_size + max_overflow`, causing worker threads to block until the ingress gateway's 30-second timeout fires a `504`.
- **gRPC deadline propagation failure (`GRPC_DEADLINE_EXCEEDED_504`)**: When `order-api` omits or overrides incoming request deadlines when calling `inventory-worker`, slow downstream stock locks pile up and stall HTTP worker slots.
- **Checkout latency spikes**: Query plan regressions or lock contention on the `order_items` table amplify both DB pool hold times and upstream gateway `504` responses.
