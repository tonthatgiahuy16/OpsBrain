---
schema_version: 1
document_id: fraud-scoring-engine-model-504-2026-11-20
document_type: incident
title: "Incident: gRPC 504 Timeouts During Model-Bundle Hot Reload"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs:
  - fraud-scoring-engine
started_at: "2026-11-20T14:30:00+07:00"
resolved_at: "2026-11-20T15:15:00+07:00"
tags:
  - incident
  - sev2
  - grpc-504
  - model-reload
  - fraud-scoring-engine
---

## Summary

On `2026-11-20` between `14:30` and `15:15+07:00`, `fraud-scoring-engine` experienced periodic `MODEL_RELOAD_504` gRPC deadline exceeded bursts (`sev2`) across all production pods. Each 15-minute model-bundle reload cycle stalled inference workers for 4–7 seconds, causing upstream `order-api` and `auth-gateway` callers to observe 504 timeouts.

## Timeline

- `14:30+07:00`: `fraud_scoring_grpc_504_critical` triggered during the first scheduled `model-bundle-v14` refresh after `v3.1.0` deployment.
- `14:38+07:00`: Responders checked `redis-feature-store` for a repeat stampede; cache hit rate was normal at `98.6%`, ruling out Redis contention.
- `14:46+07:00`: Thread dumps captured during the `14:45+07:00` reload window showed gRPC inference workers blocked on a global read-write lock held by synchronous model deserialization.
- `15:02+07:00`: Paused automated model-bundle polling via runtime config flag and pinned workers to the in-memory `model-bundle-v14` snapshot.
- `15:15+07:00`: Confirmed two consecutive 15-minute intervals passed with zero `MODEL_RELOAD_504` spikes; incident resolved.

## Root cause

In `v3.1.0`, the model-bundle loader acquired an exclusive write lock on the active scoring engine while decompressing and deserializing the larger 112-feature ensemble on the gRPC worker runtime. Because all pods shared the same 15-minute cron-aligned polling offset, the entire fleet stalled simultaneously.

## Mitigation

- Disabled scheduled hot-reloading via dynamic configuration (`model_reload_enabled=false`) until off-thread double-buffering could be implemented.
- Added staggered per-pod reload jitter to prevent fleet-wide synchronized pauses.
