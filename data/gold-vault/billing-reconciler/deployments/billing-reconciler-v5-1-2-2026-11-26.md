---
schema_version: 1
document_id: billing-reconciler-v5-1-2-2026-11-26
document_type: deployment
title: "Deploy billing-reconciler v5.1.2 to production"
document_status: active
review_state: approved
owner_team: payments-platform
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
service_refs:
  - "billing-reconciler"
environment: production
release_version: "v5.1.2"
deployed_at: "2026-11-26T16:00:00+07:00"
tags:
  - deployment
  - currency
  - rounding
---

## Summary

Production release of `billing-reconciler` `v5.1.2` adding multi-currency FX settlement support for `JPY` and `VND` zero-decimal currencies alongside `USD` and `EUR` fractional-cent splits.

## Change details

- Introduced `FxFeeCalculator` to compute gateway processing fees in settlement currency before writing `settlement_entries`.
- Converted intermediate fee percentages using IEEE-754 `float64` before casting back to minor units instead of using fixed-point `Decimal` arithmetic with `ROUND_HALF_EVEN`.

## Outcome

Within 30 minutes of deployment, cross-currency batches exhibited minor-unit rounding drift against `order-api` totals, resulting in `billing-reconciler-rounding-drift-2026-11-26`.
