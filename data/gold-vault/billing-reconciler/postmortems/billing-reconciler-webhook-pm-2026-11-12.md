---
schema_version: 1
document_id: billing-reconciler-webhook-pm-2026-11-12
document_type: postmortem
title: "Postmortem: Duplicate payment webhook ingestion (2026-11-11)"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: restricted
allowed_users:
  - "payments-lead-01"
  - "risk-lead-03"
allowed_teams:
  - "payments-platform"
  - "incident-response"
allowed_roles:
  - "staff-engineer"
  - "incident-commander"
incident_refs:
  - "billing-reconciler-dup-webhook-2026-11-11"
contributing_service_refs:
  - "billing-reconciler"
tags:
  - postmortem
  - webhook
  - idempotency
  - restricted
---

## Summary

On 2026-11-11, `billing-reconciler` `v5.1.0` suffered a `WEBHOOK_IDEMPOTENCY_BYPASS` defect that generated 142 duplicate settlement credit entries during a Redis latency spike and payment gateway retry burst. Financial exposure was contained before payout disbursement.

## Root cause

1. **Silent conflict suppression**: `WebhookIngestHandler` used `INSERT INTO webhook_events ... ON CONFLICT DO NOTHING` without inspecting `RETURNING` or affected row count, so duplicate rows were treated as newly inserted.
2. **Fail-open Redis fallback**: When the Redis `SETNX` pre-check timed out, execution fell through to the buggy SQL insert path instead of failing closed or enforcing `INSERT ... RETURNING event_id`.
3. **Missing integration test**: The test suite mocked Redis timeouts without exercising concurrent duplicate deliveries against PostgreSQL.

## Timeline and detection

- `10:30+07:00`: `billing-reconciler` `v5.1.0` deployed to production.
- `10:55+07:00`: Redis latency spike triggered fallback path; duplicate `charge.succeeded` webhooks bypassed idempotency.
- `11:08+07:00`: Alert `billing_duplicate_webhook_detected` fired in Prometheus Alertmanager.
- `11:32+07:00`: Rolled back to `v5.0.3`; compensating ledger reversals completed by `12:10+07:00`.

## Corrective actions

- Enforce `INSERT ... ON CONFLICT DO NOTHING RETURNING event_id` and abort `LedgerDispatcher.credit()` when no row is returned.
- Codify the duplicate-ledger reversal procedure in `billing-reconciler-webhook-recovery-runbook`.
- Add chaos tests simulating Redis timeouts under concurrent webhook retries in CI.
