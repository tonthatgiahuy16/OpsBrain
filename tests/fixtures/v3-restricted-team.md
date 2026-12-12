---
schema_version: 1
document_id: v3-restricted-team
document_type: runbook
title: V3 Restricted Team Escalation Runbook
document_status: active
review_state: in_review
owner_team: payments-platform
provenance_type: synthetic
access_scope: restricted
service_refs:
  - payment-service
runbook_kind: recovery
allowed_teams:
  - incident-response
tags:
  - acl
  - v3
---

# V3 Restricted Team Escalation Runbook

## Evidence

The escalation bridge code for the v3 access-control evaluation is `BRIDGE-V3-17`.
Only the incident-response team may retrieve this synthetic evidence.
