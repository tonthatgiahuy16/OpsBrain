---
schema_version: 1
document_id: auth-gateway-session-triage-runbook
document_type: runbook
title: "Runbook: Diagnosing Redis Session Cache Miss Surges on auth-gateway"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
runbook_kind: diagnosis
effective_from: "2026-11-05T00:00:00+07:00"
tags:
  - auth-gateway
  - runbook
  - redis
  - diagnosis
---

## Summary

Step-by-step diagnosis guide for investigating `REDIS_SESSION_MISS_SURGE` and `auth_gateway_redis_session_miss_ratio_warn` alerts on `auth-gateway`.

## Preconditions

- Read access to `auth-gateway` Prometheus metrics, application logs, and `redis-session-cluster` telemetry.
- Current deployment version and recent release history (`deployment` records).

## Diagnosis steps

1. **Check miss ratio vs. deployment timeline**: Compare `auth_gateway_redis_session_miss_ratio` against the latest `auth-gateway` rollout timestamp.
2. **Inspect key prefix distribution**: Verify whether `auth-gateway` pods are querying `v2:sess:` while active keys in `redis-session-cluster` remain under `v1:sess:`.
3. **Check Redis evictions and memory pressure**: Inspect `evicted_keys` and `used_memory_rss` on `redis-session-cluster` to rule out premature LRU eviction.
4. **Verify connection pool saturation**: Look for `redis: connection pool timeout` or idle-timeout churn in `auth-gateway` logs.

## Escalation and mitigation

If a key prefix mismatch or serialization regression is confirmed immediately after a deploy, roll back `auth-gateway` to the prior known-good revision and notify `incident-response`.
