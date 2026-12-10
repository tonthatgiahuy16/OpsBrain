---
schema_version: 1
document_id: notification-dispatcher-v2-7-0-2026-10-30
document_type: deployment
title: "Deployment: notification-dispatcher v2.7.0 to Production"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs: ["synthetic:derived-from-project-notes"]
access_scope: organization
service_refs: ["notification-dispatcher"]
environment: production
release_version: "v2.7.0"
deployed_at: "2026-10-30T11:00:00+07:00"
tags: ["deployment", "smtp", "timeout-config"]
---

## Summary
Production rollout of `notification-dispatcher` `v2.7.0` introducing parallelized batching for SMTP/push fan-out and updated connection pool settings for external notification gateways.

## Changes included
- Raised `worker_concurrency` from `32` to `64` per pod to absorb morning digest traffic.
- Increased external provider HTTP/SMTP read timeout from `4s` to `15s` in `provider_client.yaml` to accommodate slower attachment rendering.
- Added structured error code `EXT_PROVIDER_TIMEOUT_504` to metric labels for Prometheus scraping.

## Rollout notes
- Canary pods (`10%` traffic) showed nominal CPU and memory utilization during the initial 15-minute bake window.
- Full production rollout completed at `2026-10-30T11:00:00+07:00`, shortly before external SMTP gateway latency degraded and triggered `notification-dispatcher-ext-timeout-2026-10-30`.
