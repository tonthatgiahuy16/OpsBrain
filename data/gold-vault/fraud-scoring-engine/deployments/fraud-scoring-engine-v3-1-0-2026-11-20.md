---
schema_version: 1
document_id: fraud-scoring-engine-v3-1-0-2026-11-20
document_type: deployment
title: "Deployment: fraud-scoring-engine v3.1.0 to Production"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - fraud-scoring-engine
environment: production
release_version: "v3.1.0"
deployed_at: "2026-11-20T14:15:00+07:00"
tags:
  - deployment
  - fraud-scoring-engine
  - grpc
  - model-reload
---

## Summary

Deployed `fraud-scoring-engine` `v3.1.0` to `production` on `2026-11-20T14:15:00+07:00`. The release introduced periodic background model-bundle hot-reloading (`model-bundle-v14`) and expanded ensemble tree depth for high-value card-not-present scoring.

## Changes included

- Enabled 15-minute scheduled model-bundle polling from artifact storage with in-process deserialization.
- Increased ensemble feature vector size from 64 to 112 dimensions.
- Added gRPC deadline propagation headers for downstream telemetry correlation.

## Rollout notes

- Initial pods started serving `model-bundle-v14` cleanly at `14:15+07:00`.
- At `14:30+07:00`, the first synchronized 15-minute reload cycle triggered worker thread-pool starvation and `MODEL_RELOAD_504` gRPC deadline exceeded errors (`fraud-scoring-engine-model-504-2026-11-20`).
