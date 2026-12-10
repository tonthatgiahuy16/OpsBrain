---
schema_version: 1
document_id: fraud-scoring-engine-redis-stampede-2026-11-03
document_type: incident
title: "Incident: Feature-Store Redis Cache Stampede Causing Scoring Latency Spike"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev1
incident_status: resolved
affected_service_refs:
  - fraud-scoring-engine
started_at: "2026-11-03T10:15:00+07:00"
resolved_at: "2026-11-03T11:00:00+07:00"
tags:
  - incident
  - sev1
  - redis
  - cache-stampede
  - fraud-scoring-engine
---

## Summary

On `2026-11-03` from `10:15` to `11:00+07:00`, `fraud-scoring-engine` suffered a `sev1` latency and timeout outage (`REDIS_FEATURE_STAMPEDE`) following the `v3.0.1` rollout. Feature-store Redis hit rates dropped from `98.4%` to `31.2%`, saturating synchronous fallback queries and causing upstream gRPC 504 errors at checkout and `auth-gateway` callers.

## Timeline

- `10:15+07:00`: `fraud_feature_redis_miss_warning` and `fraud_scoring_grpc_504_critical` fired simultaneously 15 minutes after `v3.0.1` rollout.
- `10:22+07:00`: On-call initially suspected `auth-gateway` token validation throttling due to overlapping 504 symptoms on edge dashboards; verified `auth-gateway` latency remained under 6 ms.
- `10:34+07:00`: Identified synchronized 300-second key expirations in `redis-feature-store` triggering concurrent origin recomputations.
- `10:45+07:00`: Enabled single-flight request coalescing and rolled back `v3.0.1` key-prefix/TTL changes to `v3.0.0`.
- `11:00+07:00`: Feature-store hit ratio recovered above `97.8%` and gRPC 504 errors cleared.

## Root cause

`v3.0.1` migrated velocity features to a new key namespace (`fs:v3:vel:*`) with a uniform 300-second TTL and no jitter. Cold-cache backfill populated thousands of hot merchant keys in a tight window, causing them to expire simultaneously and trigger a thundering-herd stampede (`REDIS_FEATURE_STAMPEDE`) against the analytical feature store.

## Mitigation

- Rolled back `fraud-scoring-engine` to `v3.0.0` to restore previous key namespace and staggered TTLs.
- Activated emergency single-flight coalescing on feature-store miss paths to cap concurrent origin queries per entity key.
