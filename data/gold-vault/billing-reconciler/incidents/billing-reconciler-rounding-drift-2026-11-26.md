---
schema_version: 1
document_id: billing-reconciler-rounding-drift-2026-11-26
document_type: incident
title: "Cross-currency fee rounding drift in settlement batches"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
severity: sev3
incident_status: resolved
affected_service_refs:
  - "billing-reconciler"
started_at: "2026-11-26T16:30:00+07:00"
resolved_at: "2026-11-26T17:20:00+07:00"
tags:
  - incident
  - sev3
  - currency
  - rounding
---

## Summary

At `16:30+07:00` on 2026-11-26, automated reconciliation checks flagged a 1-to-2 minor-unit variance between `billing-reconciler` settlement totals and `order-api` invoice records on multi-currency transactions after deploying `v5.1.2`.

## Impact

- 318 multi-currency settlement entries (`USD` to `VND` and `EUR` to `JPY`) drifted by 1 minor unit per line item.
- End-of-day reconciliation job raised a mismatch warning and held the affected batch in `pending_review` state.
- Total cumulative variance across all 318 entries was under \$4.50 equivalent.

## Root cause

`FxFeeCalculator` introduced in `v5.1.2` performed intermediate percentage multiplication using `float64` and truncated toward zero before converting to integer minor units, rather than applying `Decimal` arithmetic with `ROUND_HALF_EVEN` per currency exponent.

## Mitigation

1. Paused the `17:00+07:00` multi-currency settlement batch export.
2. Deployed hotfix `v5.1.3` replacing `float64` fee math with fixed-point `Decimal` rounding aligned with ISO 4217 currency exponents.
3. Recomputed and patched the 318 held entries, clearing the reconciliation variance by `17:20+07:00`.
