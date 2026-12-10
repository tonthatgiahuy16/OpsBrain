---
schema_version: 1
document_id: notification-dispatcher-cb-legacy-runbook
document_type: runbook
title: "Runbook (Deprecated): Manual Circuit Breaker Reset for Notification Dispatcher"
document_status: deprecated
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
effective_from: "2026-06-01T00:00:00+07:00"
effective_until: "2026-11-18T00:00:00+07:00"
service_refs: ["notification-dispatcher"]
runbook_kind: mitigation
tags: ["runbook", "circuit-breaker", "legacy", "deprecated"]
---

## Summary
> **DEPRECATED**: Superseded by `notification-dispatcher-cb-triage-runbook` on `2026-11-18`. Do not force-close Redis circuit-breaker keys during `CB_HALF_OPEN_THRASHING`, as doing so amplifies upstream saturation.

## Preconditions
- Confirm `notification-dispatcher` pods are running `v2.6.x` or `v2.7.0` (single-region Redis breaker).
- Verify on-call engineer has write access to the production Redis cluster.

## Mitigation
1. Connect to the Redis primary holding `cb:*:state` keys.
2. Delete the stuck key (`DEL cb:smtp-primary:state` or `DEL cb:push-apns:state`) to force an immediate `CLOSED` transition.
3. Monitor `notif_external_provider_timeout_critical` for 5 minutes; if errors resume, repeat step 2.
