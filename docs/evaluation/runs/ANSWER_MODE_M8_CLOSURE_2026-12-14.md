# M8 Follow-up Closure: `hybrid_graph`, `AH2-005` Diagnosis, Holdout v4, and Durable Audit

- Date: `2026-12-14` (`+07:00`)
- Base commit: `0da7565` (`main`, PR #62)
- Runtime configuration: `OLLAMA_LLM_MODEL=qwen2.5:7b`, `OLLAMA_EMBED_MODEL=nomic-embed-text:latest`, `ANSWER_PLAN_V4_ENABLED=true` (planner `v4`), `GENERATION_PROMPT_VERSION=v2`, `ANSWER_PLAN_APPEAL_ENABLED=false`, `top_k=5`, live `uvicorn` HTTP server (`127.0.0.1`) committing `audit_events` to `opsbrain_test` (`127.0.0.1:5433`).

## 1. `AH2-005` (`backend_anchor_unsupported`) Root-Cause Diagnosis

Replaying `AH2-005` through `POST /api/v1/queries` (`strategy=hybrid`) reproduced `200 abstained` with `plan_reason=backend_anchor_unsupported` (`answer_plan_invalid_anchor_value_not_standalone`):

- Both `cit_1` (summary) and `cit_2` (details) from `warehouse-etl-sync-v1-8-2-2026-11-06` were retrieved.
- `qwen2.5:7b` selected `citation_id="cit_2"` (`7d` / `30d` and `250000` / `1000000`), but copied the `anchor` text from `cit_1` (`"The release expanded the enrichment lookback window from 7 days to 30 days"`).
- Because standalone `7` and `30` do not appear in `cit_2`, `_validate_anchor` rejected the cross-excerpt mismatch as `answer_plan_invalid_anchor_value_not_standalone`, which `answer_plan.py` safely mapped to `PlanAbstention.ANCHOR`.
- **Decision:** Keep the validator strict (no code relaxation), and record this as a verified `qwen2.5:7b` cross-excerpt attribution limitation.

## 2. `hybrid_graph` on the 19 Non-ACL M8 Cases

Raw artifact: [ANSWER_MODE_M8_HYBRID_GRAPH_2026-12-14.json](ANSWER_MODE_M8_HYBRID_GRAPH_2026-12-14.json) (merged from two same-day HTTP runs: cases 1–13 and cases 14–19 after a `600s` client `ReadTimeout` at case 14).

| Metric | `hybrid_graph` (19 non-ACL) | PR #62 `hybrid` (19 non-ACL) |
|---|---:|---:|
| Answerable answered | 10/11 (90.91%) | 10/11 (90.91%) |
| Answerable abstained | 1 (`AH2-005`) | 1 (`AH2-005`) |
| Unanswerable abstained | 8/8 (100%) | 8/8 (100%) |
| Expected citation coverage (answered) | 9/10 (`AH3-002` missed `order-api-pool-saturation-alert`) | 10/10 |
| HTTP 5xx / citation hallucinations / ACL leaks | 0 / 0 / 0 | 0 / 0 / 0 |
| API total p50 / p95 / max (s) | 129.797 / 225.912 / 244.743 | — (23-case combined: 78.088 / 148.832 / 150.074) |

**Observation on `AH3-002`:** Graph expansion introduced `order-api-grpc-pm-2026-11-09` into `top_k=5`, displacing `order-api-pool-saturation-alert` from the retrieved set (`retrieved_expected_document_ids=["order-api-http-504-alert"]`); `order-api-checkout-504-2026-11-24` was already present in the PR #62 `hybrid` results. The answer still reported both thresholds, citing `order-api-checkout-504-2026-11-24` and `order-api-http-504-alert`.

## 3. Independent Holdout v4 (`answer_mode_holdout_v4.jsonl`)

- Dataset: [answer_mode_holdout_v4.jsonl](../answer_mode_holdout_v4.jsonl) (8 new un-tuned cases across `fraud-scoring-engine`, `notification-dispatcher`, `inventory-worker`, and `mart-gate-runner`: 4 answerable, 4 unanswerable).
- Raw artifact: [ANSWER_MODE_HOLDOUT_V4_2026-12-14.json](ANSWER_MODE_HOLDOUT_V4_2026-12-14.json) (`strategy=hybrid`, `split=holdout`).

| Metric | Holdout v4 (8 cases) |
|---|---:|
| Answerable answered | 2/4 (`AH4-001`, `AH4-002`) |
| Answerable abstained (false negative) | 2/4 (`AH4-003`, `AH4-004`, both `model_unsupported`) |
| Unanswerable abstained | 4/4 (`AH4-005`–`AH4-008`) |
| Expected citation coverage (answered) | 2/2 (100%) |
| HTTP 5xx / citation hallucinations / ACL leaks | 0 / 0 / 0 |
| API total p50 / p95 / max (s) | 79.268 / 120.954 / 120.954 |

## 4. Durable Audit Verification

Both runs executed against a live `uvicorn` HTTP server with real PostgreSQL commits into `audit_events` (no session rollback). `scripts/evaluate_answer_mode.py` joined `request_id` against `audit_events` via `--audit-dsn` and recovered `plan_reason` and per-stage latencies for every abstained and answered request (`19/19` in `hybrid_graph` and `8/8` in `holdout_v4`).

## 5. Remaining Limits (Out of Scope for M8)

- Production latency targets on GPU/dedicated hardware remain unmeasured (CPU-only Ollama local runs took `79s–130s` p50).
- `answer_mode_holdout_v4.jsonl` is synthetic (`review_status=generated_holdout_v4`) and remains pending Huy's manual review. The two failed answerable cases (`AH4-003`, `AH4-004`) have matching facts in the corpus, but whether the planner received all required excerpts is not yet verified.
- The two new runs (`hybrid_graph` 19 non-ACL cases and `holdout_v4` 8 cases) do not cover the full set of ACL roles; the `0 ACL leaks` result is scoped to the current detector and the evaluated cases only.
