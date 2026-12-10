---
schema_version: 1
document_id: billing-reconciler-dup-webhook-alert
document_type: alert
title: "Alert: Duplicate payment webhook detected in billing-reconciler"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
source_system: "prometheus-alertmanager"
alert_rule_ref: "billing_duplicate_webhook_detected"
severity: warning
tags:
  - alert
  - webhook
  - idempotency
---

## Summary

Triggers a warning alert when `billing-reconciler` detects duplicate `charge.succeeded` or `refund.settled` ledger writes for the same `(provider_name, event_id)` or `WEBHOOK_IDEMPOTENCY_BYPASS` counter increments.

## Detection logic

- **Rule**: `billing_duplicate_webhook_detected` in `prometheus-alertmanager`.
- **Signal**: `increase(billing_webhook_idempotency_bypass_total[5m]) > 0` or `billing_ledger_duplicate_credit_count > 0`.

## Triage and mitigation

1. Check recent deployments on `billing-reconciler` and Redis deduplication cache latency metrics.
2. If duplicate ledger credits are confirmed, follow `billing-reconciler-webhook-recovery-runbook` to freeze payouts and issue compensating reversals.
3. Escalate to `sev2` if more than 10 transactions are affected within a 15-minute window.
