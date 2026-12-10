---
schema_version: 1
document_id: auth-gateway-jwt-error-alert
document_type: alert
title: "Alert: High JWT Validation Error Rate on auth-gateway"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "auth-gateway"
source_system: "prometheus-alertmanager"
alert_rule_ref: "auth_gateway_jwt_validation_error_rate_high"
severity: critical
tags:
  - auth-gateway
  - alert
  - jwt
  - critical
---

## Summary

Fires when `auth-gateway` returns `401 Unauthorized` due to signature verification or clock-skew errors (`JWT_CLOCK_SKEW_EXCEEDED`, `UNKNOWN_KID`) above the critical threshold.

## Trigger condition

- **Rule**: `auth_gateway_jwt_validation_error_rate_high`
- **Expression**: `sum(rate(auth_gateway_jwt_errors_total{reason=~"clock_skew|unknown_kid|sig_invalid"}[5m])) / sum(rate(auth_gateway_requests_total[5m])) > 0.05`
- **For**: `3m`

## Triage guidance

1. Check if a deployment or JWKS key rotation occurred within the last 15 minutes.
2. Break down `auth_gateway_jwt_errors_total` by `reason` label (`clock_skew` vs `unknown_kid`).
3. Verify `JWT_CLOCK_SKEW_SECONDS` configuration and JWKS cache refresh age on active pods.
