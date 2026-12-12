---
schema_version: 1
document_id: v3-restricted-payout
document_type: runbook
title: V3 Restricted Payout Reversal Runbook
document_status: active
review_state: in_review
owner_team: payments-platform
provenance_type: synthetic
access_scope: restricted
service_refs:
  - payment-service
runbook_kind: recovery
allowed_roles:
  - payments-admin
tags:
  - acl
  - v3
---

# V3 Restricted Payout Reversal Runbook

## Evidence

The payout reversal threshold for the v3 access-control evaluation is `7` minor units.
Only the payments-admin role may retrieve this synthetic evidence.
