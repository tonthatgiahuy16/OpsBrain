---
schema_version: 1
document_id: billing-reconciler-webhook-recovery-runbook
document_type: runbook
title: "Billing Reconciler Duplicate Webhook Recovery Runbook"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
runbook_kind: recovery
effective_from: "2026-11-12T00:00:00+07:00"
tags:
  - runbook
  - recovery
  - webhook
  - idempotency
---

## Summary

Active recovery procedure for containing and reversing duplicate settlement ledger entries caused by `WEBHOOK_IDEMPOTENCY_BYPASS` or `billing_duplicate_webhook_detected` alerts in `billing-reconciler`.

## Preconditions

- Confirm alert `billing_duplicate_webhook_detected` or duplicate `provider_name, event_id` rows in `settlement_entries`.
- Obtain incident commander approval before pausing automated merchant payout exports.

## Containment and recovery steps

1. **Freeze payouts**: Set `PAYOUT_EXPORT_ENABLED=false` in runtime config to prevent over-disbursement while investigating.
2. **Isolate duplicate rows**: Query `settlement_entries` grouped by `(provider_name, order_id, entry_type)` where `count(*) > 1` within the incident window.
3. **Verify against `order-api`**: Cross-check candidate duplicates against `order-api` authoritative payment capture totals.
4. **Post compensating reversals**: Execute the idempotent `reconcile_reverse_duplicates.py --dry-run` script, review the diff, and apply with `--commit` to append offsetting debit entries.
5. **Resume operations**: Confirm zero remaining duplicate balances and re-enable `PAYOUT_EXPORT_ENABLED=true`.
