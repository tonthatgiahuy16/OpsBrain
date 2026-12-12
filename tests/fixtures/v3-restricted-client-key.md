---
schema_version: 1
document_id: v3-restricted-client-key
document_type: runbook
title: V3 Restricted Client-Key Rotation Runbook
document_status: active
review_state: in_review
owner_team: payments-platform
provenance_type: synthetic
access_scope: restricted
service_refs:
  - payment-service
runbook_kind: diagnosis
allowed_roles:
  - incident-reader
tags:
  - acl
  - v3
---

# V3 Restricted Client-Key Rotation Runbook

## Evidence

The client-key rotation checkpoint for the v3 access-control evaluation is `KEYCHK-V3-42`.
Only the incident-reader role may retrieve this synthetic evidence.
