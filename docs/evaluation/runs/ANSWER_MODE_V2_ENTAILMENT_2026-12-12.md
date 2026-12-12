# V2 evidence support regression, 2026-12-12

This is development data from [v2](../answer_mode_holdout_v2.jsonl). The API ran against opsbrain_test with gold-eval-reader, hybrid top 5, Ollama 0.40.22, nomic-embed-text and qwen3:4b. Planner temperature was zero with a 512-token budget. AH2-005 stays in retrieval evaluation. No restricted ACL cases were evaluated.

## Controlled AH2-007 replay

One v1 planner decision over live evidence marked both parts supported. Parsing that same decision with the original size rule rejected it. Bypassing only that rule produced a plan. The previous success therefore depended on the rule in this reproduction. Earlier historical runs lacked the necessary attribution.

The new prompt requires direct evidence for every requested value and treats conflicting premises, different scopes and references to another source separately. The size regex was removed. A standalone v3 probe marked part 1 direct and part 2 missing. An API run with the same prompt instead proposed an unsupported short number. The model is inconsistent. An experimental v4 prompt asking the model to search all excerpts returned false positives on both 006 and 010 and was discarded. Its run was stopped early.

## Nine-case API checks with planner v3 and generator prompt v2

Each POST used the original question in answer mode. The client checked the echoed request ID against `entail-final-d90-` plus the case ID. Audit classifications below distinguish model decisions from backend rejection. This revision changes the handling of unsupported anchor values from 502 to controlled abstention. A decrease in HTTP errors alone cannot establish verifier improvement.

| Case | HTTP outcome | Audit or manual review |
| --- | --- | --- |
| AH2-006 | 200 abstained | model_unsupported |
| AH2-007 | 200 abstained | backend_anchor_unsupported |
| AH2-008 | 200 abstained | model_unsupported |
| AH2-009 | 200 abstained | model_unsupported |
| AH2-010 | 200 abstained | model_unsupported |
| AH2-003 | 200 abstained | model_unsupported, false negative |
| AH2-001 | 200 answered | Both configuration keys and the correct fallback prefix |
| AH2-002 | 200 answered | 13 gates and 1500 seconds |
| AH2-004 | 502 generation_invalid | sentence_2_identifier_not_supported_by_citation |

All five unanswerable questions abstained. Four were model refusals. AH2-003 failed despite a separate evidence-only probe containing both table names and the 60-second sweeper interval together in cit_2. A standalone experiment presenting that excerpt first still returned missing for both parts. No retrieval change was retained. AH2-008 and AH2-009 did not reach generation. Generator schema v2 now restricts citation IDs to selected evidence, with existing backend validation retained.

Focused tests on isolated PostgreSQL covered the planner, generator and query API (66 passed). Source SHA-256 values for this run follow.

- Planner v3 `a97f78680b26774342af72c4fb5b2f3f7fdd5c3b830ff2894b990e5434171ace`
- Generator v2 `4008cfd713307ad2fd94b083fb8a1f91db0b5d78ec5e1ae1fbec08519f1ba179`
- Queries `b977d8631fe64e2245eb0f91702faca604fb24e7ec9b6f6a0ff4164bda902014`

## Generator follow-up

Restored generator prompt v1 while keeping schema v2 and planner v3. Generator SHA-256 is `17268773f4c300d2cf9cb8e34d998aec19e0c69f386f5a9f833994695ffcd688`. All 21 generation tests passed. Only AH2-004 was rerun under this final combination. Request `entail-gen1-004-ff` returned HTTP 200 with `notif.outbound.v1` and `notif.outbound.dlq.v1` in 70.314 seconds. One replay cannot establish causality or stability. The nine-case result remains 7/9 and AH2-003 remains unresolved.
