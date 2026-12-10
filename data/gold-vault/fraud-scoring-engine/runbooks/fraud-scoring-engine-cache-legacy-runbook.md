---
schema_version: 1
document_id: fraud-scoring-engine-cache-legacy-runbook
document_type: runbook
title: "Legacy Runbook: Redis Feature-Store Cache Flush Recovery (REVOKED)"
document_status: revoked
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
effective_from: "2026-05-01T00:00:00+07:00"
effective_until: "2026-11-04T00:00:00+07:00"
service_refs:
  - fraud-scoring-engine
runbook_kind: recovery
tags:
  - runbook
  - revoked
  - redis
  - fraud-scoring-engine
---

## Summary

> **REVOKED (`2026-11-04`):** This runbook is deprecated and revoked following `fraud-scoring-engine-redis-stampede-2026-11-03`. Do **not** flush `redis-feature-store` during a cache miss or latency incident; use `fraud-scoring-engine-stampede-runbook` instead.

## Preconditions

- `fraud-scoring-engine` gRPC p99 latency exceeds 100 ms with elevated `redis-feature-store` key errors.
- Confirmed no active deployment rollback is in progress.

## Legacy procedure (do not execute)

1. Connect to `redis-feature-store` primary shard and run `FLUSHDB ASYNC` to clear corrupted or skewed velocity keys.
2. Restart `fraud-scoring-engine` pods in rolling batches to repopulate warm feature state.

## Why revoked

Flushing `redis-feature-store` under load forces 100% of scoring requests onto synchronous analytical fallback queries, directly triggering `REDIS_FEATURE_STAMPEDE` and cascading gRPC 504 timeouts.
