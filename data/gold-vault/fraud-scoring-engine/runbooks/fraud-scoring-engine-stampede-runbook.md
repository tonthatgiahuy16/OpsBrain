---
schema_version: 1
document_id: fraud-scoring-engine-stampede-runbook
document_type: runbook
title: "Runbook: Mitigating Redis Feature-Store Cache Stampede and gRPC 504s"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: "2026-11-04T00:00:00+07:00"
service_refs:
  - fraud-scoring-engine
runbook_kind: mitigation
tags:
  - runbook
  - mitigation
  - redis
  - cache-stampede
  - fraud-scoring-engine
---

## Summary

Standard mitigation procedure for `REDIS_FEATURE_STAMPEDE` and correlated `fraud_scoring_grpc_504_critical` alerts in `fraud-scoring-engine`. Replaces the revoked cache-flush runbook (`fraud-scoring-engine-cache-legacy-runbook`).

## Preconditions

- `fraud_feature_redis_miss_warning` or `fraud_scoring_grpc_504_critical` is firing.
- Verify `auth-gateway` upstream token-validation latency is normal (< 10 ms) to rule out edge auth contention.

## Mitigation

1. **Confirm stampede vs. model reload**:
   - Check `redis-feature-store` hit ratio and analytical fallback QPS. If hit ratio < 85%, proceed with stampede mitigation.
   - If Redis hit ratio is > 95% and 504s occur in periodic 15-minute bursts, suspect `MODEL_RELOAD_504` and disable `model_reload_enabled`.
2. **Enable single-flight coalescing**:
   - Flip runtime feature flag `feature_store_singleflight_enabled=true` to deduplicate concurrent origin lookups per entity key.
3. **Roll back recent key-schema or TTL changes**:
   - If a deployment occurred within the last 30 minutes, roll back `fraud-scoring-engine` to the previous stable release.
4. **Never flush Redis**:
   - Do not execute `FLUSHDB` or `FLUSHALL` on `redis-feature-store` during active traffic.

## Verification

- Confirm `redis-feature-store` hit ratio recovers above `97.5%` and gRPC 504 rate drops below `0.1%` for 10 consecutive minutes.
