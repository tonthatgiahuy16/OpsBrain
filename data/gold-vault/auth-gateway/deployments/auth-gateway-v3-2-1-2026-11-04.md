---
schema_version: 1
document_id: auth-gateway-v3-2-1-2026-11-04
document_type: deployment
title: "Deployment: auth-gateway v3.2.1 to production"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
environment: production
release_version: "v3.2.1"
deployed_at: "2026-11-04T14:30:00+07:00"
tags:
  - auth-gateway
  - deployment
  - production
  - redis
---

## Summary

Patch release `v3.2.1` deployed to production to migrate Redis session key serialization from JSON to MessagePack and standardize the session key prefix format.

## Changes included

- Updated session cache key prefix from `v1:sess:` to `v2:sess:` to isolate MessagePack payloads from legacy JSON entries.
- Adjusted Redis connection pool idle timeout from `120s` to `30s`.
- Restored `JWT_CLOCK_SKEW_SECONDS` default to `30` with jittered JWKS refresh on unknown `kid`.

## Rollout notes

Because the key prefix changed without a dual-read fallback, existing active sessions in Redis were bypassed immediately after pods restarted, causing a cache miss surge documented in `auth-gateway-redis-miss-2026-11-04`.
