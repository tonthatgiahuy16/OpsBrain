---
schema_version: 1
document_id: auth-gateway-ratelimit-429-2026-11-22
document_type: incident
title: "Incident: RATE_LIMIT_BURST_429 false-positive throttling on staging webhook traffic"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev3
incident_status: resolved
affected_service_refs:
  - "auth-gateway"
started_at: "2026-11-22T09:10:00+07:00"
resolved_at: "2026-11-22T09:40:00+07:00"
tags:
  - auth-gateway
  - sev3
  - rate-limiting
  - staging
---

## Summary

Integration test suites and partner webhook replays in `staging` encountered unexpected `429 Too Many Requests` (`RATE_LIMIT_BURST_429`) responses after `v3.3.0-rc1` enabled the Lua token-bucket limiter.

## Root cause

`RATE_LIMIT_BURST_CAPACITY` was configured to `10` tokens per tenant key instead of the intended `100` tokens, causing parallel webhook bursts of 25-40 concurrent requests to exhaust the bucket immediately even when sustained per-minute volume was well below quota.

## Mitigation

Updated `RATE_LIMIT_BURST_CAPACITY` to `100` and `RATE_LIMIT_REFILL_PER_SEC` to `25` in the `staging` configuration manifest, then re-ran the webhook replay suite without `429` errors.
