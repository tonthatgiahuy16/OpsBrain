---
schema_version: 1
document_id: auth-gateway-jwt-expiry-2026-10-14
document_type: incident
title: "Incident: JWT_CLOCK_SKEW_EXCEEDED and key rotation 401 failures on auth-gateway"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev1
incident_status: resolved
affected_service_refs:
  - "auth-gateway"
started_at: "2026-10-14T10:12:00+07:00"
resolved_at: "2026-10-14T11:05:00+07:00"
tags:
  - auth-gateway
  - sev1
  - jwt
  - clock-skew
---

## Summary

Following the `v3.2.0` production deployment, `auth-gateway` began rejecting valid bearer tokens with `401 Unauthorized` and error code `JWT_CLOCK_SKEW_EXCEEDED`. Approximately 28% of authenticated API requests failed during peak morning traffic.

## Timeline

- `10:00+07:00`: `v3.2.0` deployment started in production.
- `10:12+07:00`: Alert `auth_gateway_jwt_validation_error_rate_high` fired as `401` responses crossed 12% of total edge traffic.
- `10:21+07:00`: On-call confirmed `JWT_CLOCK_SKEW_EXCEEDED` errors correlated with newly minted tokens from `identity-core` nodes experiencing minor NTP drift and a scheduled JWKS key rotation.
- `10:38+07:00`: Hotfix environment override applied to set `JWT_CLOCK_SKEW_SECONDS=30` and force-reload JWKS cache.
- `11:05+07:00`: Error rate returned to baseline (< 0.05%) and incident was marked resolved.

## Root cause

Two changes in `v3.2.0` compounded: reducing `JWT_CLOCK_SKEW_SECONDS` from `60` to `5` left insufficient margin for cross-AZ clock drift on `nbf` claims, and disabling eager JWKS refresh on unknown `kid` delayed recognition of the rotated signing key by up to 5 minutes per pod.

## Mitigation

Restored `JWT_CLOCK_SKEW_SECONDS` to `30` via runtime configuration and rolled back the eager-fetch removal in the subsequent patch release.
