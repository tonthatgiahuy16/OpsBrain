---
schema_version: 1
document_id: auth-gateway-v3-2-0-2026-10-14
document_type: deployment
title: "Deployment: auth-gateway v3.2.0 to production"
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
release_version: "v3.2.0"
deployed_at: "2026-10-14T10:00:00+07:00"
tags:
  - auth-gateway
  - deployment
  - production
  - jwt
---

## Summary

Production rollout of `auth-gateway` `v3.2.0` introducing strict asymmetric JWT key rotation support, automated `kid` header lookup, and reduced default clock-skew tolerance.

## Changes included

- Tightened `JWT_CLOCK_SKEW_SECONDS` default from `60` to `5` to align with updated security compliance baselines.
- Switched JWKS background poller from eager pre-fetch on `kid` miss to a 300-second periodic refresh interval.
- Added structured error code `JWT_CLOCK_SKEW_EXCEEDED` for tokens failing `nbf` or `exp` checks outside the configured leeway.

## Rollout notes

Canary pods reached 100% traffic split at `2026-10-14T10:08:00+07:00`. Shortly after full promotion, elevated `401 Unauthorized` responses were observed on mobile and partner API clients, triggering incident `auth-gateway-jwt-expiry-2026-10-14`.
