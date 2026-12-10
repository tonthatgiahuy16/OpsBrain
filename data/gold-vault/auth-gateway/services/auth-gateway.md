---
schema_version: 1
document_id: auth-gateway
document_type: service
title: "Auth Gateway Service Overview"
document_status: active
review_state: approved
owner_team: platform-engineering
provenance_type: synthetic
source_refs:
  - "synthetic:derived-from-project-notes"
access_scope: organization
criticality: critical
tags:
  - auth-gateway
  - jwt
  - redis
  - rate-limiting
  - edge-security
---

## Summary

`auth-gateway` is the centralized edge authentication and authorization proxy for internal and external API traffic. It terminates bearer token validation, verifies JSON Web Token (JWT) signatures against the rotating JWKS keyset, hydrates active user session metadata from Redis, and enforces per-tenant token-bucket rate limits before forwarding requests to upstream microservices.

## Architecture and dependencies

- **JWKS Key Store**: Fetches and caches public signing keys from the identity issuer (`identity-core`) with a configurable refresh interval and clock-skew leeway.
- **Session Cache (`redis-session-cluster`)**: Stores short-lived session state, revocation flags, and permission scopes keyed by hashed session ID (`sess:<tenant>:<hash>`).
- **Rate Limiter**: In-process and Redis-backed distributed token bucket enforcing burst and sustained request quotas per API client and IP prefix.

## Key operational SLIs

- **Token validation latency**: p99 under 8 ms at edge.
- **JWT verification error rate**: Baseline below 0.05% excluding client-expired tokens.
- **Redis session cache hit ratio**: Expected >= 98.5% during steady-state traffic.
- **False-positive 429 rate**: Expected < 0.01% for compliant client integrations.
