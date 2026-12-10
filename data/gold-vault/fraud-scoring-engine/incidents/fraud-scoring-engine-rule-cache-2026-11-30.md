---
schema_version: 1
document_id: fraud-scoring-engine-rule-cache-2026-11-30
document_type: incident
title: "Incident: Stale Rule-Cache Fallback Serving Outdated Velocity Thresholds"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev3
incident_status: resolved
affected_service_refs:
  - fraud-scoring-engine
started_at: "2026-11-30T09:00:00+07:00"
resolved_at: "2026-11-30T09:40:00+07:00"
tags:
  - incident
  - sev3
  - rule-cache
  - fallback
  - fraud-scoring-engine
---

## Summary

On `2026-11-30` from `09:00` to `09:40+07:00`, `fraud-scoring-engine` silently fell back to a stale in-memory rule-cache snapshot (`sev3`) after a transient policy-store TLS certificate rotation failure. No gRPC 504s occurred, but newly published high-risk merchant block rules were not enforced for 40 minutes.

## Timeline

- `09:00+07:00`: Policy-store sync client failed TLS handshake after intermediate CA rotation and silently retained the prior rule snapshot.
- `09:18+07:00`: Risk operations noticed test transactions against a newly blocked BIN range were still receiving `ALLOW` dispositions.
- `09:27+07:00`: Verified `fraud-scoring-engine` logs showed `rule_sync_fallback_active` warnings without alerting because staleness exceeded the silent threshold.
- `09:35+07:00`: Reloaded the updated CA bundle across `fraud-scoring-engine` pods and forced a rule-cache refresh.
- `09:40+07:00`: Verified rule version checksum matched the policy store across all pods.

## Root cause

The rule-cache fallback mechanism was designed to keep scoring available during brief policy-store blips by serving the last known good snapshot indefinitely, without surfacing a hard alert when cache age exceeded 5 minutes.

## Mitigation

- Updated the CA trust store and triggered an immediate rule-cache synchronization across all pods.
- Scheduled follow-up work to emit a warning metric whenever rule-cache staleness exceeds 180 seconds.
