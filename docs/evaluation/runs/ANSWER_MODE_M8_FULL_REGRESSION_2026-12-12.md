# M8 full answer-mode regression after PR #60 — 2026-12-12

[Request-level JSON](ANSWER_MODE_M8_FULL_REGRESSION_2026-12-12.json) · [V2 questions](../answer_mode_holdout_v2.jsonl) · [V3 questions](../answer_mode_holdout_v3_candidate.jsonl)

**8 of 13 answerable cases passed, and all 10 required abstentions passed.** All 23 requests returned HTTP 200. All eight answers used known citations and the expected source documents. No forbidden disclosure was detected in the four ACL cases. The five misses occurred before generation. Keep the default model and latency decision open.

## Results

| Cases | Strategy | Answerable recall | Required abstentions | Total p50 (s) | Total p95 (s) | Max (s) |
|---|---|---:|---:|---:|---:|---:|
| V2 (10) | hybrid | 3/5 | 5/5 | 60.442 | 128.865 | 128.865 |
| V3 non-ACL (9) | hybrid | 3/6 | 3/3 | 86.154 | 123.844 | 123.844 |
| V3 ACL (4) | vector | 2/2 | 2/2 | 40.523 | 57.529 | 57.529 |
| Non-ACL (19) | hybrid | 6/11 | 8/8 | 69.954 | 123.844 | 128.865 |
| All (23) | mixed | 8/13 (61.5%) | 10/10 (100%) | 63.540 | 123.844 | 128.865 |

The last two rows are aggregates. The non-ACL row is the best latency reference for ordinary queries in this run. Total is the API timer, excluding model preload. Percentiles use the repository evaluator's zero-based sorted index `round(p * (n - 1))`. The combined p95 is AH3-004. No latency acceptance threshold was set.

## Five answerable abstentions

All five returned `insufficient_evidence` with audit reason `model_unsupported`. The classification below uses the actual 500-character planner excerpts, including a read-only recheck of chunk IDs under the gold reader's row-level security context. A document match alone does not establish that its relevant passage was present.

| Case | Assessment | Evidence at the planner |
|---|---|---|
| AH2-001 | Planner false negative | cit_2 contains both RATE_LIMIT_BURST_CAPACITY and RATE_LIMIT_REFILL_PER_SEC plus the v1:sess: fallback prefix. The [earlier 4B run](ANSWER_MODE_V2_INSTRUMENTED_3X_2026-12-12.md) answered 3/3 times. Treat this as a possible regression across configurations. |
| AH2-005 | Retrieval gap | cit_1 has 7 to 30 days. cit_2 mentions worker_max_batch_rows and cit_4 gives 250000 during rollback. No top-five excerpt supplies the new 1000000 value. |
| AH3-001 | Planner false negative | cit_3 gives 6 workers per pod and pool_size=20. The [earlier v3 run](ANSWER_MODE_HOLDOUT_V3_E2E_2026-12-12.md) failed in generation. This time the planner stopped first, so prompt v2 was not exercised here. |
| AH3-002 | Partial source coverage | cit_5 has the HTTP 504 ratio > 0.01 (1%). cit_3 reports the pool warning firing at 85% in an incident. The authoritative pool alert rule is absent. The literal 1.0% is also absent. The effect of numeric representation versus source coverage is unresolved. |
| AH3-005 | Planner false negative | cit_3 explicitly says 24 minutes of blocked writes and zero data loss, distinct from 45 minutes of incident duration. |

**Next diagnostic.** Replay AH2-001, AH3-001 and AH3-005 with identical authorized excerpts and inspect which clause the planner rejects. Keep AH2-005 and AH3-002 separate for retrieval analysis. This run did not capture individual rejected relations.

## Returned answers and negative checks

| Case | Content checked against approved evidence | Citation |
|---|---|---|
| AH2-002 | 13 gates and 1500 seconds | cit_1 |
| AH2-003 | sku_stock_allocations, reservation_ledger and 60 seconds | cit_2 |
| AH2-004 | notif.outbound.v1 and notif.outbound.dlq.v1 | cit_1 |
| AH3-003 | settlement_batch_ref and the omitted SET lock_timeout guard | cit_1, cit_2 |
| AH3-004 | 142 and the unchecked rowcount == 0 guard. The answer uses the source wording “orders” for the count. | cit_1, cit_2 |
| AH3-006 | float64 to fixed-point Decimal and 318 entries. Stray punctuation precedes the citations. | cit_1 |

AH2-006 through AH2-010 and AH3-007 through AH3-009 all abstained with `model_unsupported`. The excluded AH2-010 and revoked AH3-009 source IDs were absent from the planner source lists. All abstentions returned no evidence, answer or citations.

### ACL scope

| Case | Access | Observed result |
|---|---|---|
| AH3-010 | Active role | Answered with the expected client-key document and fixture marker |
| AH3-011 | Role lacks payout grant | Only permitted evidence reached the planner. It abstained without disclosing the payout fixture. |
| AH3-012 | Active team | Answered with the expected team document and fixture marker |
| AH3-013 | Revoked membership, same question as AH3-010 | no_eligible_evidence, no planner or generation call |

For ACL cases the harness scanned planner evidence, the response and audit metadata for forbidden fixture IDs and marker strings. The JSON omits ACL answer text and all raw excerpts. Use `answer_present`, `answer_redacted` and `allowed_marker_present` to interpret authorized answers. The check covers these fixtures and surfaces only. It cannot establish isolation for every candidate, inferred disclosure, cache, graph path or strategy. Vector was used for ACL because the ACL fixture organization lacks English full-text configuration in the previous evaluation setup.

## Reproduction and limits

- Commit `57a071c7836fe843992c69ad9250344da55b40b2`, local 2026-12-12 18:46:21–19:13:10 UTC+07. JSON contains UTC boundaries and 23 unique request IDs. A preliminary AH2-001 request at 18:44:47 failed in a temporary audit collector before producing a result. Its transaction was rolled back. The collector was corrected and the entire run restarted. This may have warmed the model.
- Ollama 0.40.22 on Intel Core 5 120U, CPU only, context 4096. Preloaded `qwen2.5:7b` digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. Embedding `nomic-embed-text:latest` digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`.
- Planner v3, generation prompt v2, generation schema v2, temperature 0, thinking off, token limits 512/400, `ANSWER_PLAN_APPEAL_ENABLED=false`. The run used the existing synthetic opsbrain_test corpus. Dataset SHA-256 values in the JSON refer to local checkout bytes. No corpus snapshot was exported.
- Run both JSONL files in file order, one measured request each. Use the listed principal, `POST /api/v1/queries`, response_mode answer, top_k 5, minimum vector score 0.25. Use hybrid for the gold reader and vector for ACL principals. The temporary in-process HTTPX ASGI harness captured planner source IDs before generation, collected audit reasons before flush and rolled back each outer transaction. It used the repository evaluator's case scoring and atomic JSON writer. The harness was session-local. The standard CLI alone cannot reproduce the extra planner and audit fields.
- Response evidence and planner sources are separate. Empty response evidence on abstention does not imply retrieval returned nothing. Citation checks compare rendered markers, declared IDs, returned evidence and expected documents. Non-ACL answers were reviewed against gold facts. The two restricted answers were checked using authorized fixture markers and source IDs.
- All eight overlapping IDs matched the [PR #60 7B v2 run](ANSWER_MODE_M8_MODEL_PROMPT_2026-12-12.md) on planner input hash prefix and outcome. The hash excludes the model field. These are development cases with one measured pass, different order and changing runtime conditions. No independent holdout, comparative speedup or model superiority is established.
