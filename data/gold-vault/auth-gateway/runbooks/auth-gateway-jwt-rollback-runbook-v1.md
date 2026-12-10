---
schema_version: 1
document_id: auth-gateway-jwt-rollback-runbook-v1
document_type: runbook
title: "Runbook (Deprecated): Auth Gateway JWT Signing Key Rollback v1"
document_status: deprecated
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
runbook_kind: recovery
effective_from: "2026-06-01T00:00:00+07:00"
effective_until: "2026-10-15T00:00:00+07:00"
tags:
  - auth-gateway
  - runbook
  - deprecated
  - jwt
---

## Summary

> **Deprecated as of `2026-10-15T00:00:00+07:00`**: This v1 recovery procedure targeted static mounted PEM public keys and is no longer valid for `auth-gateway` `v3.2.0+` dynamic JWKS rotation.

## Preconditions

- Confirm `auth-gateway` is running a pre-`v3.2.0` release with file-mounted public keys.
- Verify `JWT_CLOCK_SKEW_EXCEEDED` or signature mismatch errors are isolated to a recent key rotation.

## Recovery steps

1. Re-apply the previous ConfigMap revision containing the prior public key bundle.
2. Perform a rolling restart of the `auth-gateway` deployment to reload mounted key files.
3. Monitor `401` response rate until it drops below `0.05%`.
