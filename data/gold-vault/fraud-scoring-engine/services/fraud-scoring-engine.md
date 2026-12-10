---
schema_version: 1
document_id: fraud-scoring-engine
document_type: service
title: "Fraud Scoring Engine Service Overview"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
criticality: critical
dependency_refs:
  - auth-gateway
tags:
  - fraud-scoring-engine
  - risk-platform
  - redis
  - grpc
  - ml-inference
---

## Summary

`fraud-scoring-engine` evaluates real-time transaction and checkout risk scores over gRPC before payment authorization proceeds. It combines online behavioral features from a dedicated feature-store Redis cluster (`redis-feature-store`), dynamic risk rules, and serialized gradient-boosted model bundles to return a risk disposition within strict tail-latency budgets.

## Architecture and dependencies

- **Upstream Auth Dependency (`auth-gateway`)**: Incoming scoring requests carry signed service-to-service claims validated through `auth-gateway`. Downstream timeouts or connection resets in `fraud-scoring-engine` frequently surface as elevated 504s at `auth-gateway` and checkout callers.
- **Feature Store (`redis-feature-store`)**: Holds sliding-window velocity counters, device-fingerprint aggregates, and account risk profiles with short TTLs. Cache misses fall back to synchronous feature-aggregation queries against the analytical store.
- **Model Bundle Loader**: Hot-reloads versioned scoring models from object storage into worker memory without restarting the gRPC server process.
- **Rule Engine Cache**: Maintains an in-memory snapshot of active fraud rulesets refreshed periodically from the policy store.

## Key operational SLIs

- **gRPC scoring latency**: p99 under 35 ms during peak checkout traffic.
- **Feature-store Redis hit ratio**: Expected >= 97.5% under steady-state load.
- **Model reload pause**: Hot-swap overhead should remain under 200 ms per worker without blocking active RPCs.
- **Rule-cache staleness**: Policy propagation lag expected under 60 seconds.
