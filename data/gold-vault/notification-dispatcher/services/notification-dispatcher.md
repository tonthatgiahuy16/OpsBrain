---
schema_version: 1
document_id: notification-dispatcher
document_type: service
title: "Notification Dispatcher Service Overview"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
criticality: medium
tags: ["notifications", "smtp", "push", "circuit-breaker", "dlq"]
---

## Summary
`notification-dispatcher` is an asynchronous worker service responsible for delivering transactional emails (SMTP relay), mobile push notifications (APNs/FCM), and webhook callbacks. It consumes events from Kafka topic `notif.outbound.v1`, enforces per-tenant rate limits, wraps external provider calls in a circuit breaker, and routes unrecoverable messages to a dead-letter queue (`notif.outbound.dlq.v1`).

## Architecture and dependencies
- **Upstream consumers**: `auth-service`, `billing-engine`, and `order-orchestrator` publish notification intents to `notif.outbound.v1`.
- **External providers**: Primary SMTP gateway (`smtp-relay-eu.provider.example`), secondary SMTP fallback, and mobile push gateways.
- **State and queuing**: Kafka for primary and DLQ topics; Redis for per-provider circuit-breaker state and idempotency keys.

## Failure modes and operational boundaries
- **External provider latency (`EXT_PROVIDER_TIMEOUT_504`)**: When upstream SMTP or push gateways stall beyond the configured HTTP/TLS read timeout, worker goroutines saturate and retry backoffs amplify queue lag.
- **Circuit breaker thrashing (`CB_HALF_OPEN_THRASHING`)**: If `half_open_max_probes` is set too high or `failure_threshold` is evaluated over an overly short sliding window, the breaker repeatedly flips between `OPEN` and `HALF_OPEN` without allowing downstream providers to recover.
- **Dead-letter queue overflow**: Sustained `504` or `429` responses exhaust max retry attempts (`max_retries=5`), causing `notif.outbound.dlq.v1` depth to climb and delaying manual replay.
