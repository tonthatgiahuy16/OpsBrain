---
schema_version: 1
document_id: fraud-scoring-engine-v3-0-1-2026-11-03
document_type: deployment
title: "Deployment: fraud-scoring-engine v3.0.1 to Production"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - fraud-scoring-engine
environment: production
release_version: "v3.0.1"
deployed_at: "2026-11-03T10:00:00+07:00"
tags:
  - deployment
  - fraud-scoring-engine
  - redis
  - feature-store
---

## Summary

Deployed `fraud-scoring-engine` `v3.0.1` to `production` on `2026-11-03T10:00:00+07:00`. This release updated feature-key serialization for velocity counters and introduced a unified 300-second TTL across newly written `redis-feature-store` entries.

## Changes included

- Standardized feature-key namespace prefixing (`fs:v3:vel:<entity_id>`) to support multi-currency velocity windows.
- Enabled batch pipeline writes to `redis-feature-store` with a fixed 300-second expiration and no jitter offset.
- Added structured warning logs for synchronous feature-store fallback queries.

## Rollout notes

- Canary pods passed synthetic smoke checks at 10% traffic weight before full cluster rollout completed at `10:12+07:00`.
- Immediately following full rollout, `redis-feature-store` experienced synchronized key expiration and cache stampede (`fraud-scoring-engine-redis-stampede-2026-11-03`).
