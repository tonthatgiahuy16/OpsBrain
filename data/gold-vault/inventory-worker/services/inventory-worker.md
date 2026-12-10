---
schema_version: 1
document_id: "inventory-worker"
document_type: service
title: "Inventory Worker Service"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
criticality: high
tags:
  - inventory
  - postgresql
  - kafka
  - payments
---

## Summary

The `inventory-worker` service is a high-criticality background consumer cluster owned by `payments-platform`. It processes SKU stock reservation, release, and commit events from Kafka topics (`inventory.reservations.v1`) and persists row-level inventory balances in the primary PostgreSQL `inventory_db` cluster.

## Architecture and Dependencies

- **Upstream Messaging**: Consumes partitioned reservation commands from Kafka consumer group `inventory-worker-prod`.
- **Primary Datastore**: Executes transactional `SELECT ... FOR UPDATE` and batch `UPDATE` statements against `sku_stock_allocations` and `reservation_ledger` tables in PostgreSQL.
- **Background Sweeper**: Runs an internal periodic cleanup loop every 60 seconds to expire stale `PENDING` reservations whose TTL has elapsed.

## Operational Characteristics

Because checkout flows frequently reserve multi-item carts concurrently, batch reservation transactions must acquire locks on multiple SKU rows in a deterministic order. Unsorted batch lock acquisition or long-running sweeper transactions can trigger `PG_40P01_DEADLOCK_DETECTED` errors, while slow batch commits can exceed `max.poll.interval.ms` and provoke `KAFKA_REBALANCE_LAG_SPIKE` storms across the consumer group.
