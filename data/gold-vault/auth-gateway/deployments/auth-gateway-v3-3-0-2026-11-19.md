---
schema_version: 1
document_id: auth-gateway-v3-3-0-2026-11-19
document_type: deployment
title: "Deployment: auth-gateway v3.3.0-rc1 to staging"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
environment: staging
release_version: "v3.3.0-rc1"
deployed_at: "2026-11-19T16:20:00+07:00"
tags:
  - auth-gateway
  - deployment
  - staging
  - rate-limiting
---

## Summary

Release candidate `v3.3.0-rc1` deployed to `staging` to validate distributed token-bucket rate limiting and dual-read Redis session migration logic before production promotion.

## Changes included

- Replaced fixed-window rate limiter middleware with a Lua-backed sliding token-bucket implementation in Redis.
- Added configuration keys `RATE_LIMIT_BURST_CAPACITY` and `RATE_LIMIT_REFILL_PER_SEC`.
- Implemented fallback reads for `v1:sess:` keys when `v2:sess:` misses occur.

## Verification status

Staging soak tests passed for session hydration, though synthetic burst traffic profiles in `staging` underestimated real webhook fan-out concurrency.
