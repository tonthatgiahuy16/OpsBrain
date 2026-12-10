---
schema_version: 1
document_id: "inventory-worker-rebalance-2026-11-15"
document_type: incident
title: "Kafka Consumer Rebalance Storm on Inventory Worker (2026-11-15)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev2
incident_status: resolved
affected_service_refs:
  - "inventory-worker"
started_at: "2026-11-15T14:25:00+07:00"
resolved_at: "2026-11-15T15:10:00+07:00"
tags:
  - incident
  - kafka
  - rebalance
  - sev2
---

## Summary

At 14:25+07:00 on November 15, 2026, the `inventory-worker-prod` Kafka consumer group entered a sustained rebalance storm (`KAFKA_REBALANCE_LAG_SPIKE`), pushing partition lag above 180,000 messages and delaying checkout stock confirmations by up to 4 minutes.

## Root cause

Release `v2.1.4` increased `RESERVATION_BATCH_SIZE` to `200` and added synchronous retry backoff on `PG_40P01_DEADLOCK_DETECTED` inside the Kafka poll thread. During a flash-sale burst, several worker pods spent more than `30000` ms processing a single batch, exceeding `max.poll.interval.ms`. The Kafka broker evicted those consumers and initiated group rebalances, which redistributed partitions to remaining pods and caused cascading poll-interval timeouts.

## Mitigation

- Reduced `RESERVATION_BATCH_SIZE` from `200` to `40` via dynamic runtime config at 14:42+07:00.
- Temporarily scaled `inventory-worker` replicas from 16 to 24 to absorb the accumulated partition lag.
- Rebalances stabilized by 14:54+07:00 and consumer lag cleared below alert thresholds at 15:10+07:00.
