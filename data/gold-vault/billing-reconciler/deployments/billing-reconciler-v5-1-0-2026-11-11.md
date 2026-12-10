---
schema_version: 1
document_id: billing-reconciler-v5-1-0-2026-11-11
document_type: deployment
title: "Deploy billing-reconciler v5.1.0 to production"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
environment: production
release_version: "v5.1.0"
deployed_at: "2026-11-11T10:30:00+07:00"
tags:
  - deployment
  - webhook
  - idempotency
---

## Summary

Production deployment of `billing-reconciler` `v5.1.0` introducing an async webhook pre-parser and a refactored Redis-backed fast-path deduplication cache ahead of PostgreSQL persistence.

## Change details

- Replaced synchronous `webhook_events` table lookup with a Redis `SETNX` pre-check in `WebhookIngestHandler`.
- Added fallback logic to continue processing when Redis returns a transient timeout, intending to rely on the database unique constraint.
- Accidentally switched the SQL insert to `INSERT ... ON CONFLICT DO NOTHING` without propagating the conflict flag to the downstream ledger dispatcher.

## Outcome

Under a gateway retry burst 25 minutes after rollout, the missing conflict propagation allowed duplicate payment webhooks to emit duplicate ledger credits (`billing-reconciler-dup-webhook-2026-11-11`).
