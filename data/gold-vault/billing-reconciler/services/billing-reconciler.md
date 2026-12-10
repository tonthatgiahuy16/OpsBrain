---
schema_version: 1
document_id: billing-reconciler
document_type: service
title: "Billing Reconciler Service"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
criticality: critical
dependency_refs:
  - "order-api"
tags:
  - billing
  - payments
  - postgresql
  - settlement
---

## Summary

`billing-reconciler` is the core settlement and ledger reconciliation service owned by `payments-platform`. It consumes payment provider webhooks, matches settled charges against orders from `order-api`, and persists double-entry ledger records in PostgreSQL.

## Architecture and dependencies

- **Upstream dependencies**: `order-api` (order totals, currency codes, and line-item tax breakdowns), external payment gateway webhook streams.
- **Primary datastore**: PostgreSQL `billing_ledger` cluster with high-throughput inserts on `settlement_entries` and `webhook_events`.
- **Idempotency model**: Inbound webhooks are deduplicated via a composite unique key on `(provider_name, event_id)` before triggering ledger mutations.

## Operational notes

Because `billing-reconciler` holds strict financial consistency guarantees, any `ACCESS EXCLUSIVE` table lock on `settlement_entries` immediately stalls both webhook ingestion and end-of-day batch settlement. Schema changes must use non-blocking DDL patterns with explicit `lock_timeout` guards.
