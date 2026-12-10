---
schema_version: 1
document_id: fraud-scoring-engine-stampede-pm-2026-11-04
document_type: postmortem
title: "Postmortem: Feature-Store Redis Cache Stampede After v3.0.1 Rollout"
document_status: active
review_state: approved
owner_team: incident-response
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: restricted
allowed_users:
  - risk-lead-03
  - oncall-lead-01
allowed_teams:
  - risk-platform
  - incident-response
allowed_roles:
  - staff-engineer
  - incident-commander
tags:
  - postmortem
  - redis
  - cache-stampede
  - fraud-scoring-engine
incident_refs:
  - fraud-scoring-engine-redis-stampede-2026-11-03
contributing_service_refs:
  - fraud-scoring-engine
---

## Summary

On `2026-11-03`, `fraud-scoring-engine` experienced a 45-minute `sev1` outage (`REDIS_FEATURE_STAMPEDE`) immediately following the `v3.0.1` production deployment. Synchronized 300-second TTL expirations in `redis-feature-store` caused cache hit rates to collapse to `31.2%`, saturating fallback origin queries and inducing gRPC 504 timeouts across `auth-gateway` and checkout callers.

## Root cause

`v3.0.1` introduced a new velocity key namespace (`fs:v3:vel:*`) with a fixed 300-second TTL and no randomized jitter. Because canary and initial production pods backfilled hot merchant keys in a tight burst, thousands of keys expired at the same second and bypassed single-flight protection.

## Lessons learned

- Shared upstream 504 symptoms on `auth-gateway` dashboards delayed initial triage by 12 minutes; service-level Redis miss correlation must be checked first when edge 504s spike.
- Legacy cache-flush recovery procedures (`fraud-scoring-engine-cache-legacy-runbook`) are unsafe during a stampede because flushing `redis-feature-store` amplifies origin load.

## Action items

- Enforce mandatory `±20%` TTL jitter and single-flight request coalescing on all `redis-feature-store` write and fallback paths.
- Revoke `fraud-scoring-engine-cache-legacy-runbook` and publish `fraud-scoring-engine-stampede-runbook` for on-call mitigation.
