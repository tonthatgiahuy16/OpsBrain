# M8 planner v4 experiment — 2026-12-12

**Keep v3 as the default.** V4 recovered two of the three targeted answers and retained all ten required abstentions. It introduced one HTTP 502, failing the zero-increase gate. It also lost AH2-004 and answered AH3-002 using a secondary source for one threshold.

[Measured v4 requests](ANSWER_MODE_M8_PLANNER_V4_2026-12-12.json) · [V3 baseline](ANSWER_MODE_M8_FULL_REGRESSION_2026-12-12.json) · [Baseline review](ANSWER_MODE_M8_FULL_REGRESSION_2026-12-12.md)

## Decision

| Metric | V3 | V4 |
|---|---:|---:|
| Answerable requests returning answers | 8/13 | 10/13 |
| Answers citing all expected documents, out of 13 answerable requests | 8/13 | 9/13 |
| Target answers (AH2-001, AH3-001, AH3-005) | 0/3 | 2/3 |
| Required abstentions | 10/10 | 10/10 |
| Unknown citation IDs | 0 | 0 |
| ACL cases meeting fixture checks | 4/4 | 4/4 |
| HTTP 5xx | 0 | 1 |
| Total p50 / p95 / max in seconds | 63.540 / 123.844 / 128.865 | 60.076 / 138.616 / 150.475 |

The first row counts returned answers. The second adds expected-document coverage as a diagnostic, without claiming automatic semantic validation. The totals include failures. The repository evaluator uses the sorted zero-based index round(p × (n − 1)). For AH3-001 the audit supplied the elapsed time. No latency budget was set.

| V4 subset | Answers | Required abstentions | HTTP 5xx | p50 / p95 (s) |
|---|---:|---:|---:|---:|
| V2 hybrid | 3/5 | 5/5 | 0 | 59.595 / 150.475 |
| V3 hybrid | 5/6 | 3/3 | 1 | 99.683 / 138.616 |
| V3 ACL vector | 2/2 | 2/2 | 0 | 43.476 / 43.722 |

## Changed outcomes

| ID | V3 → V4 | Review |
|---|---|---|
| AH2-001 | Abstained → answered | Both rate-limit keys and the v1:sess: fallback prefix are supported by cit_2. |
| AH3-001 | Abstained → HTTP 502 | Both parts classified direct. Generation validation reported answer_part_missing. The failed response text was unavailable in the measured run. |
| AH3-005 | Abstained → answered | Zero data loss (cit_3) and 24 minutes of blocked writes (cit_1). |
| AH2-004 | Answered → abstained | Both parts classified direct. The backend rejected an unsupported anchor. |
| AH3-002 | Abstained → answered | The ratio 0.01 equals 1%. The 85% pool value came from an incident timeline (cit_3), not the expected pool alert rule. Both citation IDs exist. The incident alone does not establish the configured threshold. |

AH2-005 remained an abstention. Its reason changed from model_unsupported to backend_anchor_unsupported. AH2-003 and AH3-004 retained their answers. No outcome changes occurred among the ten required abstentions.

## Separate diagnostic replays

After measurement, two requests were replayed using the same authorized chunk IDs, the gold reader's row-level security context and matching planner input hashes. Neither replay contributes to the metrics.

- **AH2-004.** The first anchor combined the service name with a paraphrase of the topic sentence. That string was absent from cit_1. The parser returned answer_plan_invalid_anchor_not_in_excerpt. The exact topic names were available. Preserve the anchor guard.
- **AH3-001.** The plan required 6 workers per pod and 20. The replay answer included both values, ending the second sentence with `20. [cit_3]`. The identifier extractor returned an empty set for `20.` and recognized `20` when the final period was removed. The unchanged missing_answer_parts check returned (2,) and then () when just that period was removed. This demonstrates a validation false negative on replay. The original 502 has the same error code but its exact text was not retained. A separate regression test should distinguish sentence punctuation from decimals and compound identifiers before changing shared validation.

## Method and limits

- Local run 2026-12-12 20:21:09–20:49:27 UTC+07. Base commit `57a071c7836fe843992c69ad9250344da55b40b2` plus the working-tree source files hashed in JSON. One observation per development case. The three targeted cases ran first, followed by the remaining cases in dataset order. V3 ran earlier in a different order. These are descriptive results from a selected set.
- Enable `ANSWER_PLAN_V4_ENABLED=true` and `ANSWER_PLAN_APPEAL_ENABLED=false` for this experiment only. Default v3 remains available with the v4 flag off. V4 uses one relation per part and an enum of authorized IDs plus the empty refusal value. The backend derives support from direct and uses the existing checks. Prompt wording and schema changed together, so this run cannot attribute gains to either alone.
- Ollama 0.40.22, qwen2.5:7b, nomic-embed-text:latest, generation prompt and schema v2, temperature 0, planner/generation limits 512/400, thinking disabled. The JSON records digests, dataset hashes, strategy, timestamps, request IDs, stage latency and per-part relations. The model was preloaded. No external model service was used.
- In-process FastAPI POST /api/v1/queries, answer mode, top_k 5, synthetic opsbrain_test corpus, dataset principals. The temporary harness used the repository case evaluator and captured planner and audit metadata before rolling back each request. No persistent audit rows or corpus snapshot were created. The same ordered source IDs, versions and chunks reached both planners wherever called. AH3-013 stopped before planning. All 19 non-ACL payload hashes were reproduced for each version from the corresponding source lists.
- For AH3-010 and AH3-012 the expected authorized document and fixture marker were present. AH3-011 and AH3-013 returned no answer, evidence or citations. Forbidden fixture IDs and marker strings were checked at planner input, response and audit metadata. No forbidden disclosure was detected on these surfaces. ACL answer text and excerpts are omitted. This is limited to the four vector fixtures and does not establish isolation across other strategies.
- Local focused verification with the default configuration and explicit v4 tests covered test_answer_plan, test_generation, test_evaluate_answer_mode and test_query_api. **104 passed in 10.35s**. The full software suite was not rerun for this experiment.
