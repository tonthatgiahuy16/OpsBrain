---
schema_version: 1
document_id: auth-gateway-redis-pm-2026-11-05
document_type: postmortem
title: "Postmortem: SEV-2 Redis Session Cache Miss Surge (2026-11-04)"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
incident_refs:
  - "auth-gateway-redis-miss-2026-11-04"
contributing_service_refs:
  - "auth-gateway"
tags:
  - auth-gateway
  - postmortem
  - redis
  - session-cache
---

## Summary

On `2026-11-04`, deploying `auth-gateway` `v3.2.1` caused a `REDIS_SESSION_MISS_SURGE` event for 47 minutes because the session cache key prefix changed from `v1:sess:` to `v2:sess:` without dual-read compatibility.

## Root cause

The MessagePack serialization change in `v3.2.1` intentionally introduced a new key prefix (`v2:sess:`) to avoid deserialization collisions with JSON payloads. However, no fallback read to `v1:sess:` was implemented, effectively cold-starting the session cache during peak afternoon traffic.

## Action items

- Require dual-read fallback (`v2:sess:` -> `v1:sess:`) for any Redis keyspace or serialization migration.
- Add pre-promotion staging soak checks that assert session cache hit ratio remains >= 95% across rolling restarts.
- Publish `auth-gateway-session-triage-runbook` to standardize Redis miss ratio diagnosis.
