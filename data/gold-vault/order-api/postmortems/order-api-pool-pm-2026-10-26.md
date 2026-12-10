---
schema_version: 1
document_id: order-api-pool-pm-2026-10-26
document_type: postmortem
title: Postmortem — Sev1 HTTP 504 DB Pool Exhaustion (2026-10-25)
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - synthetic:derived-from-project-notes
access_scope: restricted
allowed_users:
  - payments-lead-01
  - oncall-lead-01
allowed_teams:
  - payments-platform
  - incident-response
allowed_roles:
  - staff-engineer
  - incident-commander
incident_refs:
  - order-api-pool-504-2026-10-25
contributing_service_refs:
  - order-api
tags:
  - postmortem
  - sev1
  - pool-exhaustion
  - http-504
  - order-api
---

## Summary

A 54-minute Sev1 outage on `2026-10-25` caused 42% of `order-api` checkout traffic to fail with HTTP `504` gateway timeouts. The incident was triggered by `v4.1.0` holding SQLAlchemy DB sessions open across external RPCs, exhausting the connection pool (`ORDER_DB_POOL_EXHAUSTED`).

## Root cause

`CheckoutSessionMiddleware` in `v4.1.0` opened a transactional DB session at request entry before calling `auth-gateway` and `inventory-worker`. Under afternoon traffic spikes, downstream RPC tail latency kept connections checked out for 2–4 seconds per request, exhausting `pool_size + max_overflow` (30 connections/pod) and blocking incoming requests until the ingress 30s timeout fired.

## Contributing factors

- **Ineffective initial mitigation**: The legacy runbook (`order-api-pool-bump-runbook-v1`) instructed on-call to scale pods horizontally and bump `pool_size`, which amplified `orders-pg-prod` connection saturation without releasing held transactions.
- **Canary traffic mismatch**: The `13:00+07:00` canary window had too little concurrency to expose pool hold-time amplification.

## Action items

- Split DB session scope so transactions open only after `auth-gateway` and `inventory-worker` calls complete.
- Deprecate `order-api-pool-bump-runbook-v1` and publish `order-api-504-triage-runbook` with explicit DB-wait vs. downstream-RPC isolation steps.
- Add CI load-test gate verifying `db_pool_checkout_duration_seconds` p99 remains under 120 ms.
