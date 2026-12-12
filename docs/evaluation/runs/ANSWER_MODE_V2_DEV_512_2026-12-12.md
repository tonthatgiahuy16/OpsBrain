# V2 planner regression with 512 tokens — 2026-12-12

The [v2 dataset](../answer_mode_holdout_v2.jsonl) is development data. The live API used `opsbrain_test`, `gold-eval-reader`, hybrid retrieval with top_k 5, Ollama 0.40.22, `nomic-embed-text` and `qwen3:4b`. The planner used prompt v1, temperature 0 and num_predict 512. Planner SHA-256 was `0b13662612dced0f63590c50db383367a67d444497548a3c284a07d374295d46`.

## Three requests before the full run

Direct POST requests to `/api/v1/queries` used the original questions in answer mode. The API echoed each request ID and the matching audit events supplied stage times.

| Request ID | HTTP 200 result | Verifier ms | Total ms | Review |
| --- | --- | ---: | ---: | --- |
| plan-512-e163-AH2-002 | answered | 23749 | 48358 | 13 gates and retained 1500-second timeout |
| plan-512-e163-AH2-004 | answered | 40400 | 55489 | Input `notif.outbound.v1` and DLQ `notif.outbound.dlq.v1` |
| plan-512-e163-AH2-007 | abstained | 20452 | 21027 | `insufficient_evidence`, no generation, empty citations |

All three passed. The previous 256-token run recorded truncation after 73.2 seconds in the AH2-004 verifier. One successful observation does not establish a latency improvement. The audit does not distinguish a model abstention from a backend support check on AH2-007.

## Full development rerun

[Evaluator output](ANSWER_MODE_V2_DEV_512_2026-12-12.json) from `scripts/evaluate_answer_mode.py --split holdout --dataset-version answer-mode-v2-dev-512` records six answers, one abstention and three HTTP 502 errors. Manual review gives **4/10 passes** including three complete answers and one correct abstention. The evaluator's 5/7 measures the answer/abstain decision on HTTP 200 responses only. No unknown citation ID was observed. This set has no restricted ACL cases.

| Cases | Review |
| --- | --- |
| AH2-001, AH2-002, AH2-004 | Complete with expected sources. AH2-004 verifier took 41.7 s. |
| AH2-007 | Correct abstention again. |
| AH2-005 | Partial. The batch change from 250000 to 1000000 is missing. |
| AH2-006, AH2-010 | False positives. Staging details do not establish production timing. The active runbook does not support the claimed legacy command. |
| AH2-003, AH2-009 | HTTP 502, `answer_part_missing`. |
| AH2-008 | HTTP 502, `sentence_1_citation_id_malformed`. |

The ten sequential audit events matched the HTTP outcomes and all seven available total times. Error codes were matched by order because the evaluator omits request IDs. Verifier p95 was 50.4 s on seven HTTP 200 results and 55.0 s across all ten audit events using the evaluator's percentile convention. The previous [regression](ANSWER_MODE_HOLDOUT_V2_REGRESSION_2026-12-12.md) had six HTTP errors and zero correct abstentions. The full regression still fails.
