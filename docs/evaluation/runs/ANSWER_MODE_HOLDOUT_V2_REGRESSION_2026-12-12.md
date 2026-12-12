# Answer-mode v2 development regression — 2026-12-12

## Scope and provenance

This reruns all 10 frozen v2 cases through `scripts/evaluate_answer_mode.py` and the live `POST /api/v1/queries` endpoint. V2 is **development/regression data** because its first-run failures informed code changes. The evaluator uses `--split holdout` because that is its supported CLI label; this run is **not** an independent holdout result. The frozen dataset was not edited (SHA-256 `37289fcc0f1e487eef91499e1fcde9892788f66e460050e1f33d8d46bfeed01a`).

- [Raw API run](ANSWER_MODE_HOLDOUT_V2_REGRESSION_2026-12-12.json): 15,058 bytes, SHA-256 `6bbd2e3fee3f67a2d053f48c6d5445b5f8435caea04ec2ca3dbb223e91584461`, completed `2026-12-11T18:05:10Z` (2026-12-12 local).
- Current uncommitted workspace, branch `feat/answer-generation-strict-citations`, `HEAD 8d29a51`. Source SHA-256: `answer_plan.py` `569dc766c857cc0ecb26efbd37b0c4ad4a027f9055956d85d980459bd4a7a45a`; `generation.py` `2323354c86d95a66e3839b2b4aa440a75123ec19f344c63a9af9ea00b6d6506d`; `queries.py` `cde632c3c1fb46490c4e09340f91ef17fee4bca9c8f4c724bda11861f3a9238e`.
- Temporary `opsbrain-api:latest` container with read-only source bind; existing `opsbrain_test` synthetic corpus; local Ollama `0.40.21`, `qwen3:4b` digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`, `nomic-embed-text:latest` digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`. Strategy `hybrid`, `top_k=5`, `gold-eval-reader`. No restricted ACL case.
- Command: `python scripts/evaluate_answer_mode.py --dataset docs/evaluation/answer_mode_holdout_v2.jsonl --split holdout --dataset-version answer-mode-holdout-v2-dev-regression --base-url http://127.0.0.1:8010 --tokens-json <local temp tokens.json> --strategy hybrid --top-k 5 --timeout 600 --output docs/evaluation/runs/ANSWER_MODE_HOLDOUT_V2_REGRESSION_2026-12-12.json`.

The first attempted run returned ten immediate `503 authentication_unavailable` errors because PowerShell/Docker argument parsing damaged the JSON token map. It was overwritten, and the recorded raw run above is the successful rerun after the token map was loaded through a local Docker env-file. The file and bearer token remain outside Git.

## Results

| Measure | First v2 run | This regression run |
| --- | ---: | ---: |
| `200 answered` | 1 | 4 |
| `200 abstained` | 4 | 0 |
| HTTP `502` | 1 | 6 |
| HTTP `503` | 4 | 0 |
| Answerable answered | 0/5 | 2/5 |
| Unanswerable correctly abstained | 4/5 | 0/5 |
| Citation IDs absent from returned evidence | 0 observed | 0 observed |

The evaluator's `abstention_accuracy=0.5` covers only four HTTP 200 responses: two answerable cases answered and two unanswerable cases answered incorrectly. It excludes six HTTP errors and does not imply 50% answer quality. No restricted ACL case is present, so `acl_leak_cases=[]` is not an ACL validation result.

| Case | Result | Manual review / audit code |
| --- | --- | --- |
| AH2-001 | `200 answered` | **Pass.** Answer names both `RATE_LIMIT_BURST_CAPACITY` and `RATE_LIMIT_REFILL_PER_SEC`, plus `v1:sess:`; cites the intended deployment. |
| AH2-002 | `502 generation_invalid` | Audit: `answer_plan_invalid`; no answer returned. |
| AH2-003 | `502 generation_invalid` | Audit: `answer_part_missing`; no answer returned. |
| AH2-004 | `502 generation_invalid` | Audit: `answer_plan_invalid`; no answer returned. |
| AH2-005 | `200 answered` | **Partial.** Answer includes 7→30 days and names `worker_max_batch_rows`, but omits 250000→1000000. A separate `evidence_only` probe at `top_k=5` found the 7/30-day chunk and a related 250000 chunk, but **no excerpt containing 1000000**. The missing new value is a retrieval coverage limit; the answer's partial acceptance is also a generation/coverage limitation. |
| AH2-006 | `200 answered` | **False positive.** Question asks for an exact production promotion time; answer only describes a staging deployment before promotion. |
| AH2-007 | `502 generation_invalid` | Audit: `answer_plan_invalid`; no abstention returned. |
| AH2-008 | `502 generation_invalid` | Audit: `sentence_1_citation_id_malformed`; no abstention returned. |
| AH2-009 | `502 generation_invalid` | Audit: `answer_part_missing`. The earlier unsupported “1 partition” answer did **not** pass HTTP 200 here, but the correct outcome was abstention, not 502. |
| AH2-010 | `200 answered` | **False positive.** The active runbook mentions a revoked cache-flush runbook to replace it; the answer treats that mention as the revoked runbook's prescribed command. The revoked source was not returned. |

Audit codes were read from the ten `query.failed`/`query.executed` events in `opsbrain_test` ordered by request time; audit stores validation codes and stage timings, not question or evidence text. The raw evaluator output cannot attach stage timings to HTTP errors, so its latency summary covers only HTTP 200 cases.

## Latency

| Stage, HTTP 200 only | Count | Mean | p50 | p95 |
| --- | ---: | ---: | ---: | ---: |
| Retrieval | 4 | 0.9 s | 0.7 s | 1.8 s |
| Verifier (one planner call) | 4 | 52.0 s | 49.8 s | 67.8 s |
| Generation | 4 | 18.6 s | 15.7 s | 29.5 s |
| Total | 4 | 71.5 s | 64.9 s | 99.1 s |

`AH2-001`: verifier 67.8 s, generation 29.5 s, total 99.1 s. Across **all ten requests**, including HTTP errors, audit verifier latency averaged 54.5 s (p50 49.8 s, p95 78.6 s, nearest-rank method). Three 502s failed in planning before generation. The first v2 run recorded verifier/planner p95 71.9 s on five HTTP 200 requests with two model calls, but the case mix and outcomes differ; this rerun confirms one call in code and actual stage times, **not** a measured 50% speedup.

## Gate

**Regression gate fails for answer quality and abstention.** `AH2-001` now passes; `AH2-009` is blocked instead of returning the unsupported answer. However, only 1/5 answerable cases has a manually complete answer, 0/5 unanswerable cases abstain, and six requests return 502. Keep v2 as development data. This run does not create or score a new holdout.
