---
schema_version: 1
document_id: billing-reconciler-dup-webhook-2026-11-11
document_type: incident
title: "Duplicate payment webhook ingestion bypassing idempotency"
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
  - "billing-reconciler"
started_at: "2026-11-11T10:55:00+07:00"
resolved_at: "2026-11-11T12:10:00+07:00"
tags:
  - incident
  - sev2
  - webhook
  - idempotency
---

## Summary

Following the `v5.1.0` deployment on 2026-11-11, a transient Redis latency spike combined with a gateway retry burst triggered `WEBHOOK_IDEMPOTENCY_BYPASS` in `billing-reconciler`. Duplicate `charge.succeeded` webhooks were processed as new events, creating duplicate ledger credit entries for 142 transactions.

## Impact

- 142 orders received duplicate settlement credit rows in `settlement_entries`.
- Automated payout jobs were paused manually at `11:12+07:00` to prevent over-disbursement.
- No external merchant payouts were executed with duplicate funds.

## Root cause

`WebhookIngestHandler` in `v5.1.0` fell back to database insertion when the Redis `SETNX` check timed out, but used `INSERT INTO webhook_events ... ON CONFLICT DO NOTHING` without checking `rowcount == 0`. As a result, duplicate events silently bypassed the SQL uniqueness guard and still invoked `LedgerDispatcher.credit()`.

## Mitigation

1. Halted automated payout exports and enabled strict circuit-breaker mode on `billing-reconciler` webhook consumers.
2. Rolled back `billing-reconciler` to `v5.0.3` (restoring synchronous `SELECT` + `INSERT` idempotency verification) at `11:32+07:00`.
3. Executed compensating reversal entries for the 142 duplicate ledger rows using `billing-reconciler-webhook-recovery-runbook` draft steps and resumed payouts at `12:10+07:00`.
