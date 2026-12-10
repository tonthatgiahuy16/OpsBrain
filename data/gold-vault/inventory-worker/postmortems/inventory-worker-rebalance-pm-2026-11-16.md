---
schema_version: 1
document_id: "inventory-worker-rebalance-pm-2026-11-16"
document_type: postmortem
title: "Postmortem: Inventory Worker Kafka Rebalance Storm (2026-11-15)"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
incident_refs:
  - "inventory-worker-rebalance-2026-11-15"
contributing_service_refs:
  - "inventory-worker"
tags:
  - postmortem
  - kafka
  - rebalance
---

## Summary

On November 15, 2026, `inventory-worker` `v2.1.4` suffered a 45-minute Kafka consumer rebalance storm (`KAFKA_REBALANCE_LAG_SPIKE`) during afternoon flash-sale traffic, spiking consumer lag above 180,000 messages.

## Root cause

Increasing `RESERVATION_BATCH_SIZE` to `200` coupled with synchronous deadlock retry backoff (`500ms` * up to 5 attempts) inside the Kafka poll loop caused batch processing time to exceed `max.poll.interval.ms` (`30000` ms). Once the broker evicted slow consumers, partition reassignment overloaded surviving replicas, triggering a cascading rebalance loop.

## Action Items

1. Decouple PostgreSQL batch execution and deadlock retries from the Kafka poll thread using a bounded internal worker queue with `pause()`/`resume()` backpressure.
2. Cap `RESERVATION_BATCH_SIZE` at `50` and align `max.poll.interval.ms` (`120000` ms) with worst-case retry budgets.
3. Add Prometheus alert `inventory_kafka_consumer_lag_warning` to surface lag growth before rebalance storms escalate.
