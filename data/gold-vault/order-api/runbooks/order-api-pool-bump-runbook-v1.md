---
schema_version: 1
document_id: order-api-pool-bump-runbook-v1
document_type: runbook
title: Legacy Mitigation Runbook — Bump order-api DB Pool & Scale Pods
document_status: deprecated
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: organization
effective_from: "2026-07-01T00:00:00+07:00"
effective_until: "2026-10-26T00:00:00+07:00"
service_refs:
  - order-api
runbook_kind: mitigation
tags:
  - runbook
  - deprecated
  - pool-exhaustion
  - order-api
---

## Summary

> **DEPRECATED**: This runbook was deprecated on `2026-10-26` following `order-api-pool-504-2026-10-25`. Do **not** blindly increase `pool_size` or scale `order-api` replicas during `ORDER_DB_POOL_EXHAUSTED` incidents; use `order-api-504-triage-runbook` instead.

## Preconditions

- Active `order_api_db_pool_utilization_warning` or `ORDER_DB_POOL_EXHAUSTED` log burst.
- Confirmed `orders-pg-prod` connection headroom below 60% of `max_connections`.

## Mitigation

1. Increase `SQLALCHEMY_POOL_SIZE` from `20` to `35` and `SQLALCHEMY_MAX_OVERFLOW` to `15` in the runtime config map.
2. Scale `order-api` Deployment replicas by +4 pods to distribute connection wait queues.
3. Monitor HTTP `504` rate for 10 minutes.

## Why this was deprecated

During `order-api-pool-504-2026-10-25`, executing this procedure pushed `orders-pg-prod` past `max_connections` and worsened lock contention across all checkout pods.
