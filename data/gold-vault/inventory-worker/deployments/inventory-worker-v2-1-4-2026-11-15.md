---
schema_version: 1
document_id: "inventory-worker-v2-1-4-2026-11-15"
document_type: deployment
title: "Inventory Worker v2.1.4 Production Deployment"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "inventory-worker"
environment: production
release_version: "v2.1.4"
deployed_at: "2026-11-15T14:00:00+07:00"
tags:
  - deployment
  - inventory-worker
  - v2.1.4
---

## Summary

Production deployment of `inventory-worker` release `v2.1.4` on November 15, 2026 at 14:00+07:00. This release updated Kafka consumer client libraries and increased the default reservation batch window to improve throughput.

## Changes Included

- Upgraded Kafka consumer SDK to `3.8.1` with cooperative sticky assignor enabled.
- Increased `RESERVATION_BATCH_SIZE` from `50` to `200` and `RESERVATION_FLUSH_MS` to `100`, while keeping `max.poll.interval.ms` at `30000` ms.
- Added synchronous retry backoff (`500ms` base, up to 5 attempts) on transient `PG_40P01_DEADLOCK_DETECTED` exceptions inside the poll loop.

## Rollout Notes

- Deployed across all 16 production replicas via rolling update between 14:00+07:00 and 14:15+07:00.
- Under afternoon flash-sale traffic, synchronous deadlock retries combined with larger batches pushed poll-loop execution past `30000` ms, triggering `KAFKA_REBALANCE_LAG_SPIKE` (`inventory-worker-rebalance-2026-11-15`).
