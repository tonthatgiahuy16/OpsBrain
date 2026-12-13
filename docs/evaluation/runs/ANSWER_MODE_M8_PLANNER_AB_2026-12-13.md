# M8 planner v3 and v4 on the same 23 development cases

**Keep v3 as the default.** Both planners returned seven answers with all required sources. V4 recovered AH2-001 but lost AH2-004. It returned four HTTP 5xx responses against two for v3. Neither met the zero-error gate. Latency has no acceptance threshold.

[Raw paired requests](ANSWER_MODE_M8_PLANNER_AB_2026-12-13.json) | [Replay script](../../../scripts/benchmark_answer_planners.py)

## Results

| Measure | v3 | v4 |
|---|---:|---:|
| Required sources available in planner input, answerable cases | 12/13 | 12/13 |
| Answered, all answerable cases | 7/13 | 7/13 |
| Answered with all expected documents and reviewed facts | 7/13 (53.85%) | 7/13 (53.85%) |
| Answered on the eight answerable pairs with two HTTP 200 responses | 6/8 | 6/8 |
| Answerable cases ending in abstention | 4 | 2 |
| Required abstentions | 10/10 | 10/10 |
| ACL scenarios, included in the 23 cases | 4/4 | 4/4 |
| Observed ACL leaks / unknown citation IDs | 0 / 0 | 0 / 0 |
| HTTP 502 / 503 | 0 / 2 | 1 / 3 |
| API total p50 / p95, seconds | 98.241 / 146.986 | 98.931 / 167.762 |
| Client elapsed p50 / p95, seconds | 98.399 / 147.133 | 99.085 / 167.924 |

Strict recall uses the fixed denominator of 13, counts failed requests as misses and requires complete expected document coverage. The evaluator's citation rate alone uses answered cases with known expected sources as its denominator. Content review here compares returned facts with the approved development examples and checks synthetic ACL markers. It is a manual review by the agent on a reused set. These are descriptive measurements with one completed attempt per planner per case.

## Diagnosis

- Both planners missed AH2-005. V3 rejected support and v4 failed anchor validation. V4 also rejected the anchor on AH2-004. V3 returned both required Kafka identifiers.
- V4 returned both required configuration keys and the correct fallback prefix for AH2-001. Both planners returned the 13 gates and 1500-second timeout on AH2-002, both tables and the 60-second interval on AH2-003.
- AH3-001 produced a v3 abstention and a v4 HTTP 502 with `generation_invalid` and `answer_part_missing`. The recorded error does not establish which token caused the failure.
- Both AH3-002 inputs lacked `order-api-pool-saturation-alert` in the top five. Both requests also ended in HTTP 503. Even with a successful generation the current source set cannot meet full citation coverage.
- V3 returned the column and missing lock timeout guard on AH3-003. V4 returned the Decimal change and 318 entries on AH3-006. The opposite arm failed with HTTP 503 in each pair. AH3-005 was an abstention on v3 and a 503 on v4. This run does not confirm the earlier v4 recovery.
- On AH3-004 both answers give 142 and the missing rowcount check. Both use the cited excerpt's wording "orders" while the question uses "transactions". This review credits the count and guard. Requiring the literal unit would reduce both scores to 6/13.
- All five 503 responses have `generation_unavailable`, 120.496 to 120.970 seconds of verifier latency and no generation timing. This is consistent with the 120-second verifier limit. The recorded API errors do not independently establish a transport cause. Retry or timeout changes belong in a separate experiment.
- AH3-010 and AH3-012 had the allowed answer marker and expected source. AH3-011 and AH3-013 abstained. Checks cover restricted fixture IDs and markers in observed planner and generator input, response and audit details, plus source identities for excluded and revoked documents. ACL answers are redacted. This is a bounded fixture check.

## Method and run integrity

- Local time in Vietnam on 2026-12-13 from 00:09:21 to 01:27:29. Base commit `dcde4ca839978fadfbb76e3acd479760d6a78a81` with local changes. File hashes, dataset hashes, request IDs, UTC times, source IDs and per-stage timings are in the JSON. The base commit alone does not contain the experiment.
- Ollama 0.40.22 on Intel Core 5 120U CPU. Model `qwen2.5:7b` digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. Embedding `nomic-embed-text:latest` digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`. Model preloaded. Generation v2, schema v2, appeal disabled, 400 generation tokens, verifier and generator timeouts of 120 and 300 seconds.
- Local seeded test PostgreSQL, 19 hybrid and four ACL vector cases per arm, top five, minimum score 0.25. Requests used FastAPI via in-process ASGI with real embedding and generation calls to local Ollama. The test session rolled back terminal audit writes after flush. This run does not check persisted audit rows or external HTTP transport.
- V3 ran first on odd-numbered pairs and v4 first on even pairs. All 22 pairs reaching the planner had identical ordered sources and evidence context hashes. AH3-013 stopped before planning on both arms. No checked-out DB connection was observed at planner or generator entry. These are entry samples.
- The observer stopped twice before any planner call on the affected request. On AH2-010 it treated a reference in the active runbook as retrieval of the retired source. On AH3-011 it treated an empty expected source list as an empty read grant. The corrected checks use source identity for retired documents and the fixture principal's grants for restricted documents. See `interruptions` in the JSON for both excluded observer attempts. The first 18 completed requests used an in-memory wrapper, the next 22 used the first saved runner, and the last six used the corrected runner. Each restart rechecked model and dataset hashes and preloaded the model. The three segments may differ in cache state and CPU load. No completed request was replaced or retried.
- Latency includes all 23 recorded outcomes per arm, including errors. API total comes from response or audit. Client elapsed surrounds the ASGI call. The evaluator uses the sorted observation at zero-based index `round((n - 1) * p)`. With 23 observations p95 is the second largest.
- Reproduce with a local seeded `opsbrain_test` and matching model/configuration using `python -m scripts.benchmark_answer_planners docs/evaluation/runs/ANSWER_MODE_M8_PLANNER_AB_replay.json` from the repository root. Use a fresh output path. A fresh run uses the final observer throughout. The historical comparison flag and restart metadata are specific to this run.

## Per-case outcomes

| Case | Expected | v3 | API seconds | v4 | API seconds |
|---|---|---|---:|---|---:|
| AH2-001 | Answer | Model abstain | 106.598 | Answered | 158.127 |
| AH2-002 | Answer | Answered | 88.332 | Answered | 133.357 |
| AH2-003 | Answer | Answered | 126.441 | Answered | 95.552 |
| AH2-004 | Answer | Answered | 142.957 | Anchor rejected | 95.306 |
| AH2-005 | Answer | Model abstain | 53.278 | Anchor rejected | 114.522 |
| AH2-006 | Abstain | Model abstain | 66.616 | Model abstain | 60.881 |
| AH2-007 | Abstain | Model abstain | 101.661 | Model abstain | 98.931 |
| AH2-008 | Abstain | Model abstain | 79.689 | Model abstain | 79.047 |
| AH2-009 | Abstain | Model abstain | 81.964 | Model abstain | 101.518 |
| AH2-010 | Abstain | Model abstain | 78.461 | Model abstain | 78.722 |
| AH3-001 | Answer | Model abstain | 116.471 | 502 | 163.083 |
| AH3-002 | Answer | 503 | 123.632 | 503 | 123.145 |
| AH3-003 | Answer | Answered | 175.860 | 503 | 122.537 |
| AH3-004 | Answer | Answered | 146.986 | Answered | 175.389 |
| AH3-005 | Answer | Model abstain | 121.422 | 503 | 122.682 |
| AH3-006 | Answer | 503 | 123.269 | Answered | 167.762 |
| AH3-007 | Abstain | Model abstain | 98.241 | Model abstain | 92.450 |
| AH3-008 | Abstain | Model abstain | 89.770 | Model abstain | 89.621 |
| AH3-009 | Abstain | Model abstain | 109.324 | Model abstain | 118.908 |
| AH3-010 | Answer | Answered | 56.937 | Answered | 76.339 |
| AH3-011 | Abstain | Model abstain | 22.687 | Model abstain | 21.111 |
| AH3-012 | Answer | Answered | 48.250 | Answered | 57.398 |
| AH3-013 | Abstain | Abstained | 0.019 | Abstained | 0.021 |
