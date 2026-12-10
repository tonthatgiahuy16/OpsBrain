---
schema_version: 1
document_id: auth-gateway-jwt-pm-2026-10-15
document_type: postmortem
title: "Postmortem: SEV-1 JWT Clock-Skew and Key Rotation Outage (2026-10-14)"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: restricted
allowed_users:
  - "sec-lead-01"
  - "oncall-lead-01"
allowed_teams:
  - "platform-engineering"
  - "incident-response"
allowed_roles:
  - "staff-engineer"
  - "incident-commander"
incident_refs:
  - "auth-gateway-jwt-expiry-2026-10-14"
contributing_service_refs:
  - "auth-gateway"
tags:
  - auth-gateway
  - postmortem
  - jwt
  - security
---

## Summary

A 53-minute SEV-1 outage occurred on `2026-10-14` after `auth-gateway` `v3.2.0` tightened `JWT_CLOCK_SKEW_SECONDS` to `5` and removed eager JWKS refresh on unknown `kid` headers. Restricted security telemetry and NTP skew audits are captured in this postmortem.

## Root cause

1. **Tight clock-skew threshold**: `identity-core` token minters exhibited 6-9 seconds of transient NTP drift relative to edge nodes, causing valid `nbf` claims to fail with `JWT_CLOCK_SKEW_EXCEEDED`.
2. **Delayed JWKS propagation**: Removing on-demand JWKS fetch meant pods held stale keysets for up to 300 seconds after a scheduled signing key rotation.
3. **Outdated rollback procedure**: The existing `auth-gateway-jwt-rollback-runbook-v1` assumed static PEM key mounts rather than dynamic JWKS endpoints, slowing initial triage by 12 minutes.

## Action items

- Enforce a minimum `JWT_CLOCK_SKEW_SECONDS` floor of `30` in Helm schema validation.
- Restore rate-limited eager JWKS refresh whenever an unseen `kid` is encountered.
- Deprecate `auth-gateway-jwt-rollback-runbook-v1` and publish updated JWKS recovery guidance.
