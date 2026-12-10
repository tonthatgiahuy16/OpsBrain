---
schema_version: 1
document_id: notification-dispatcher-v2-7-2-2026-11-17
document_type: deployment
title: "Deployment: notification-dispatcher v2.7.2 to Production"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
service_refs: ["notification-dispatcher"]
environment: production
release_version: "v2.7.2"
deployed_at: "2026-11-17T13:30:00+07:00"
tags: ["deployment", "circuit-breaker", "half-open"]
---

## Summary
Production release of `notification-dispatcher` `v2.7.2` intended to tighten circuit-breaker sensitivity and reduce `EXT_PROVIDER_TIMEOUT_504` blast radius by failing fast during provider brownouts.

## Changes included
- Replaced fixed `open_cooldown_seconds: 30` with jittered backoff (`5s` base).
- Updated `circuit_breaker.yaml`: set `half_open_max_probes: 25` and `success_threshold: 1` (previously `half_open_max_probes: 3`, `success_threshold: 5`).
- Enabled per-pod local fallback metrics when Redis circuit-breaker state synchronization lags.

## Rollout notes
- Deployed at `2026-11-17T13:30:00+07:00` across all 12 production pods.
- Within 15 minutes of deployment, a brief upstream push gateway jitter pushed the breaker into `HALF_OPEN`, where `success_threshold: 1` and `half_open_max_probes: 25` caused continuous `CB_HALF_OPEN_THRASHING`.
