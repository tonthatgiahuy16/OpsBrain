---
schema_version: 1
document_id: auth-gateway-redis-miss-2026-11-04
document_type: incident
title: "Incident: REDIS_SESSION_MISS_SURGE after auth-gateway v3.2.1 rollout"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs:
  - "auth-gateway"
started_at: "2026-11-04T14:48:00+07:00"
resolved_at: "2026-11-04T15:35:00+07:00"
tags:
  - auth-gateway
  - sev2
  - redis
  - session-cache
---

## Summary

After `auth-gateway` `v3.2.1` rolled out to production, the Redis session cache hit ratio dropped from 99.1% to 14.3%, triggering `REDIS_SESSION_MISS_SURGE` warnings and forcing every active user request to re-hydrate session metadata from the primary identity database.

## Timeline

- `14:30+07:00`: `v3.2.1` deployed to production with the `v2:sess:` key prefix.
- `14:48+07:00`: Alert `auth_gateway_redis_session_miss_ratio_warn` triggered as cache miss ratio exceeded 65%; upstream database read latency climbed from 4 ms to 95 ms.
- `15:02+07:00`: Platform on-call identified that `v3.2.1` pods were writing and reading `v2:sess:` exclusively while active sessions remained under `v1:sess:`.
- `15:18+07:00`: Rolled back `auth-gateway` deployment to `v3.2.0` (with `JWT_CLOCK_SKEW_SECONDS=30` env override preserved).
- `15:35+07:00`: Cache hit ratio recovered above 97% and database read pool saturation cleared.

## Root cause

`v3.2.1` introduced a breaking Redis key namespace change (`v1:sess:` to `v2:sess:`) without a dual-read migration path, invalidating the warm session cache across all active user sessions simultaneously.

## Mitigation

Rolled back to `v3.2.0` and required dual-read support (`v2:sess:` with `v1:sess:` fallback) before re-attempting the serialization upgrade.
