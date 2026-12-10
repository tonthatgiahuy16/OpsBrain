# M7 graph candidate threshold — 2026-12-11

## Change and verification

- Graph chunks that fail both `QUERY_MIN_VECTOR_SCORE` and the ACL-bounded full-text IDF coverage gate are discarded before slot filling or tail competition. `select_graph_expansion_hits` also rejects any graph hit with `rrf_score <= 0`.
- TDD: the empty-slot unit test failed before the fix because it returned an extra zero-score graph hit; it passed after the fix. The API test covers a graph target with cosine `0.30`, a zero-cosine target, and a restricted target.
- Full pytest on isolated `opsbrain_m8_suite_clean`: `335 passed, 5 skipped in 90.48s`. The five concurrency tests were skipped because `OPSBRAIN_CONCURRENCY_DATABASE_URL` was not set.

## API evaluation

All runs used the same `gold-eval-org` corpus in `opsbrain_test`, local Ollama at `127.0.0.1:11434`, `nomic-embed-text` (768 dimensions, configured revision `null`), `top_k=5`, and `response_mode=evidence_only`. The evaluator ran through `POST /api/v1/queries`; local token files were supplied outside Git. The paired `hybrid` controls were run in the same session as `hybrid_graph`. Latency p95 uses linear interpolation over sorted per-case `latency_ms.total` values.

| Set | Strategy | DocR@5 | SecR@5 | ACL leaks | Latency mean / p95 |
| --- | --- | ---: | ---: | ---: | ---: |
| DEV (16) | hybrid | 1.0000 | 0.8261 | 0 | 913.9 / 1066.5 ms |
| DEV (16) | hybrid_graph | 1.0000 | 0.8261 | 0 | 1149.1 / 1687.5 ms |
| V2 (16) | hybrid | 1.0000 | 0.9412 | 0 | 989.1 / 1214.0 ms |
| V2 (16) | hybrid_graph | 1.0000 | 0.9412 | 0 | 1126.6 / 1554.2 ms |
| M8 (65) | hybrid | 0.8608 (68/79) | 0.5102 (50/98) | 0 | 1039.7 / 1566.0 ms |
| M8 (65) | hybrid_graph | 0.8861 (70/79) | 0.5204 (51/98) | 0 | 1155.5 / 1583.6 ms |

There were no per-case document or section recall regressions against paired hybrid controls. M8 gains were `GQ-034` (+1 document) and `GQ-064` (+1 document, +1 section), matching the reported Hướng 1 aggregate. Of 82 returned graph evidence items across the three sets, none had `rrf <= 0` or lacked both a qualifying vector score and full-text score. Retrieval abstention accuracy remained `1.0` in all six runs.

Raw runs: [DEV hybrid](hybrid_threshold_control_dev_2026-12-11.json), [DEV graph](hybrid_graph_threshold_dev_2026-12-11.json), [V2 hybrid](hybrid_threshold_control_v2_2026-12-11.json), [V2 graph](hybrid_graph_threshold_v2_2026-12-11.json), [M8 hybrid](hybrid_threshold_control_m8_2026-12-11.json), [M8 graph](hybrid_graph_threshold_m8_2026-12-11.json).

Graph adds mean latency of 235.2 ms on DEV, 137.5 ms on V2, and 115.8 ms on M8 in these paired runs. This slice closes the threshold contract; it does not establish a production latency target.
