---
schema_version: 1
document_id: "inventory-worker-kafka-lag-alert"
document_type: alert
title: "Alert: Inventory Worker Kafka Consumer Lag Warning"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "inventory-worker"
source_system: "prometheus-alertmanager"
alert_rule_ref: "inventory_kafka_consumer_lag_warning"
severity: warning
tags:
  - alert
  - prometheus
  - kafka
  - consumer-lag
---

## Summary

Fires when consumer group `inventory-worker-prod` accumulates sustained partition lag on `inventory.reservations.v1`, serving as an early indicator of slow PostgreSQL batch commits or an impending `KAFKA_REBALANCE_LAG_SPIKE` storm.

## Trigger Condition

- **Metric**: `sum(kafka_consumergroup_lag{consumergroup="inventory-worker-prod", topic="inventory.reservations.v1"}) > 25000`
- **For**: `5m`
- **Severity**: `warning` (routes to `#payments-platform-alerts`)

## Triage and Mitigation

1. Check consumer group rebalance rate (`kafka_consumergroup_rebalance_rate`) and pod logs for `max.poll.interval.ms` eviction warnings.
2. Inspect `inventory-worker` batch size (`RESERVATION_BATCH_SIZE`) and PostgreSQL deadlock retry rates.
3. If lag is climbing due to slow batch processing, reduce `RESERVATION_BATCH_SIZE` via runtime config and scale `inventory-worker` replicas up to match partition count.
