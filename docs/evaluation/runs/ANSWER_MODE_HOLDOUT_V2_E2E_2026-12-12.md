# Answer-mode holdout v2 E2E — 2026-12-12

## Scope and provenance

This is the **first run** of the Huy-approved holdout v2. The set was frozen before the run for multi-part sufficiency/generation and revoked-source handling. It does **not** test restricted ACL behavior. The API was run from the current uncommitted workspace on `feat/answer-generation-strict-citations` (`HEAD 8d29a51`) in a temporary `opsbrain-api:latest` container with a read-only source bind, against `opsbrain_test` and its 107-document synthetic `gold-eval-org` corpus. Ollama used `qwen3:4b` for verifier/planner/generator and `nomic-embed-text` for retrieval; strategy `hybrid`, `top_k=5`, CPU host.

- Frozen dataset: [`answer_mode_holdout_v2.jsonl`](../answer_mode_holdout_v2.jsonl), SHA-256 `37289fcc0f1e487eef91499e1fcde9892788f66e460050e1f33d8d46bfeed01a`.
- [Raw API run](ANSWER_MODE_HOLDOUT_V2_E2E_2026-12-12.json): 13,372 bytes, SHA-256 `9fbe1cdd199020d02c1744623584e803c43b0e5958c9c09b1b7994121cace8fe`; `run_at=2026-12-11T17:25:14Z` (2026-12-12 local).
- Source hashes at run time: `answer_plan.py` `e63c4f962731057eb6c1e33140f782c8246798af7161006a1807264b08efb658`; `generation.py` `72147bd06a5f340cfc0507c61da9d373bdebea5dd3543aa791168a76bf5ec54d`; `queries.py` `5d15d61c58b932d61a9dd6082c1a31e510f5420d9295f747f063206cce629ead`.
- The evaluator sent `POST /api/v1/queries` with `response_mode=answer`. Tokens stayed in the local temporary directory; neither token map nor bearer token is in the raw run.

## Result

| Outcome | Cases |
| --- | ---: |
| `200 answered` | 1 |
| `200 abstained` | 4 |
| `503 generation_unavailable` | 4 |
| `502 generation_invalid` | 1 |
| Answerable answered | **0/5** |
| Unanswerable correctly abstained | **4/5** |
| Citation IDs absent from returned evidence | 0 observed |

The evaluator's `abstention_accuracy=4/5` covers only the five HTTP `200` responses; it excludes all five HTTP errors. It must not be read as 80% answer quality. The returned answer on `AH2-009` is factually unsupported despite a valid citation ID. The dataset has no restricted ACL cases, so the detector's zero ACL leaks is not an ACL result.

| Case | HTTP/result | Review |
| --- | --- | --- |
| AH2-001 | `503 generation_unavailable` | Secondary evidence-only probe retrieved the intended deployment plus related auth-gateway notes. A separate planner reproduction chose the correct deployment, but built a combined anchor for two keys that was not an exact excerpt substring and raised `answer_plan_invalid`. The original `503` audit does not store a planner-specific detail, so its exact subcause is unconfirmed. |
| AH2-002 | `503 generation_unavailable` | Answerable case failed before answer; specific planner subcause unconfirmed. |
| AH2-003 | `503 generation_unavailable` | Answerable case failed before answer; specific planner subcause unconfirmed. |
| AH2-004 | `503 generation_unavailable` | Answerable case failed before answer; specific planner subcause unconfirmed. |
| AH2-005 | `502 generation_invalid` | Audit recorded `answer_part_missing`. Root-cause classification: **retrieval coverage at `top_k=5`**. A secondary evidence-only probe retrieved the intended deployment's lookback excerpt, but not the chunk containing `worker_max_batch_rows=1000000`; related incident/alert notes occupied the remaining slots. The generator could not receive the missing value. |
| AH2-006 | `200 abstained` | Correct: production promotion time absent. |
| AH2-007 | `200 abstained` | Correct: no new connection pool size. |
| AH2-008 | `200 abstained` | Correct: partition count and retention absent. |
| AH2-009 | `200 answered` | **False positive.** Answer cited `inventory-worker` and asserted `inventory-worker-prod uses 1 partition`; the cited excerpt names the consumer group but no partition count. This is an unsupported numeric claim that citation membership and the current identifier regex did not catch. |
| AH2-010 | `200 abstained` | Correct: revoked legacy command not used. |

The only response with an answer had a citation ID present in `evidence[]`, but that citation did not support its partition-count claim. For HTTP error cases, the evaluator receives no `evidence[]`; its empty retrieved/cited lists do not establish retrieval failure. The secondary evidence-only probes above are separate requests and are labeled accordingly.

AH2-005 is tracked separately as a retrieval `top_k=5` coverage failure. This slice does not change ranking or document/chunk diversity. Recheck it after a retrieval diversity change; do not count it as a generator-only failure. This attribution comes from the secondary probe, not from the original error response alone.

Latency values in the raw run exist only for HTTP `200` cases: retrieval p95 `848 ms`, verifier/planner p95 `71,851 ms`, generation count `1` at `19,466 ms`, total p95 `91,831 ms`. The five error cases have no stage timings in the evaluator output; `query.failed` audit has stage timings without evidence or text.

## Gate

**Fail.** Do not close the answer-planner PR or claim independent answer quality from this implementation. Preserve this raw run as the independent baseline. Diagnosing or changing the planner based on these outcomes turns holdout v2 into development data; a fresh human-reviewed set is then needed for the next independent quality claim.

## Post-run development check

After the frozen first run, two focused fixes used its failures as regression cases: a planner part can require two exact anchors, and short standalone numbers such as `1 partition` require citation support. The full suite then passed on a fresh, isolated PostgreSQL `tmpfs` database: **374 passed, 5 skipped in 39.65s**. The five skipped concurrency tests had no separate concurrency DB configured.

A **separate development smoke run** on `AH2-001` and `AH2-009` is stored in [`ANSWER_MODE_HOLDOUT_V2_DEV_SMOKE_2026-12-12.json`](ANSWER_MODE_HOLDOUT_V2_DEV_SMOKE_2026-12-12.json) (SHA-256 `0de59d04237eedd42b6417fe49a0dc1b5fc2c08e066d36484d4386be4bde13bf`). Both returned `502 generation_invalid`; audit codes were `answer_part_missing` for `AH2-001` and `sentence_2_identifier_not_supported_by_citation` for `AH2-009`. The unsupported one-partition claim is now blocked, but `AH2-001` still fails to return a complete answer. This smoke run is **development evidence**, not a new independent holdout score. The frozen dataset file and initial raw run were not changed.
