---
schema_version: 1
document_id: fraud-scoring-engine-model-pm-2026-11-21
document_type: postmortem
title: "Postmortem: gRPC 504 Timeouts During Model-Bundle Hot Reload"
document_status: active
review_state: approved
owner_team: risk-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
tags:
  - postmortem
  - grpc-504
  - model-reload
  - fraud-scoring-engine
incident_refs:
  - fraud-scoring-engine-model-504-2026-11-20
contributing_service_refs:
  - fraud-scoring-engine
---

## Summary

On `2026-11-20`, `fraud-scoring-engine` suffered recurring 4–7 second `MODEL_RELOAD_504` stalls every 15 minutes (`sev2`) after deploying `v3.1.0`. Disabling automated model-bundle polling restored normal tail latency without requiring a full binary rollback.

## Root cause

The `v3.1.0` model loader deserialized the expanded 112-feature `model-bundle-v14` artifact while holding an exclusive write lock on the active inference engine. Because every pod polled on the same 15-minute clock boundary, all replicas stalled concurrently and caused `order-api` and `auth-gateway` gRPC deadlines to expire.

## Lessons learned

- Artifact deserialization and tree-index initialization must happen off the request-serving thread pool before swapping an immutable pointer.
- Periodic background jobs across stateless replicas require per-pod jitter to avoid fleet-wide synchronized latency spikes.

## Action items

- Refactor model-bundle loading to use lock-free double buffering with background pre-warming.
- Add synthetic load-test verification for hot-reload pauses under peak gRPC concurrency before re-enabling automated polling.
