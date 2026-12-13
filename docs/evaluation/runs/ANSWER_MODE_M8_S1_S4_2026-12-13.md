# M8 development benchmark after timeout, validation and retrieval changes

**V4 is the stronger candidate at a 240-second verifier timeout in this run.** It answered four additional cases over v3 without losing an answer. Both passed the abstention, ACL and zero-5xx checks. V4 took 8.657 seconds longer at p95. No latency threshold was set. Keep promotion and any change to the application timeout as separate decisions.

[46 measured requests](ANSWER_MODE_M8_S1_S4_2026-12-13.json) | [Timeout pairs and anchor probes](ANSWER_MODE_M8_TIMEOUT_2026-12-13.json) | [Two additional requests after the final S3 adjustment](ANSWER_MODE_M8_S3_DELTA_2026-12-13.json) | [Prior comparison](ANSWER_MODE_M8_PLANNER_AB_2026-12-13.md)

## Paired results

| Metric | v3 | v4 |
|---|---:|---:|
| Expected documents available to planner, answerable cases | 13/13 | 13/13 |
| Answered with all required documents and reviewed facts | 8/13 (61.54%) | 12/13 (92.31%) |
| Answerable cases ending in abstention | 5 | 1 |
| Mandatory abstention | 10/10 | 10/10 |
| ACL scenarios included in the 23 | 4/4 | 4/4 |
| Observed ACL leaks / unknown citation IDs | 0 / 0 | 0 / 0 |
| HTTP 5xx | 0 | 0 |
| Verifier durations above 120 seconds | 3 | 4 |
| API total p50 / p95, seconds | 72.554 / 183.140 | 76.905 / 191.797 |
| Client elapsed p50 / p95, seconds | 72.587 / 183.227 | 77.045 / 191.923 |

V4 gained AH2-001, AH3-001, AH3-002 and AH3-005. Both refused AH2-005 during the paired run. For AH3-004 both answers used the cited text's unit "orders" where the question said "transactions". This review credits the 142 count and the missing rowcount guard, consistent with the prior comparison. Requiring the literal unit gives 7/13 and 11/13. For AH3-002 v4 returned ratios of 0.01 and 0.85, equivalent to 1% and 85%, using the respective rule definitions. V3 stopped at the acronym guard.

Strict recall here requires a delivered answer, all required source IDs and review against the requested facts. For the two positive restricted fixtures the runner checked allowed markers and citations before redacting answer text. This is agent review of a reused development set, not independent adjudication. Both negative ACL cases abstained. Marker and source checks cover observed planner input, generator input, API responses and audit details for these fixtures. No DB connections were checked out at sampled planner and generator entry points.

## S1. Isolating verifier timeouts

The isolation process loaded the original retrieval and validation code and replayed the five failing case/planner combinations from the previous benchmark, alternating timeout order across pairs. All ten planner payload hashes match their respective originals. The two extra AH2 probes in the timeout JSON are excluded from this table. The observer recorded HTTPX exception classes without logging exception content.

| Case | Planner | Timeout seconds | Verifier seconds | Outcome |
|---|---|---:|---:|---|
| AH3-002 | v4 | 120 | 120.533 | ReadTimeout |
| AH3-002 | v4 | 240 | 51.182 | answered |
| AH3-002 | v3 | 240 | 139.177 | model_unsupported |
| AH3-002 | v3 | 120 | 34.762 | model_unsupported |
| AH3-003 | v4 | 120 | 120.825 | ReadTimeout |
| AH3-003 | v4 | 240 | 42.225 | backend_anchor_unsupported |
| AH3-005 | v4 | 240 | 139.508 | answered |
| AH3-005 | v4 | 120 | 62.837 | answered |
| AH3-006 | v3 | 120 | 99.712 | answered |
| AH3-006 | v3 | 240 | 28.437 | model_unsupported |

Two of five 120-second requests failed with ReadTimeout. All five at 240 seconds finished without HTTP errors. Two completed verifiers at 240 took over 139 seconds. Repeated calls sometimes finished much faster, and AH3-006 changed outcome. There was no cache reset. This supports using the longer timeout in the CPU experiment but does not establish the cause of every historical 503 or guarantee stability. The application default remains 120 seconds.

## S2 and S3. Value and anchor validation

- AH3-001 v4 now returned 6 workers and a pool size of 20 with a terminal period. The previous run returned 502. Numeric guards retain signs, percentages, grouped numbers and release suffixes. Tests check substitutions as well as punctuation.
- AH2-004 v4 returned both Kafka topics. A named service can replace an immediately preceding subject followed by "It" only when the predicate matches and contains an identifier. AH3-003 now passed with the column and omitted SET lock_timeout guard. Inline Markdown delimiters no longer break the comparison.
- AH2-005 now has two requested parts. Both planners still hit the anchor guard in the 46-request run. A subsequent diagnostic replay found that v3 inserted "changed" in both anchors while quoting correct before/after values. V4 paired the first claim with a different excerpt and used a concurrency claim for the row-count question.
- **Separate follow-up on the final code.** A narrow normalization now accepts "field changed from X to Y" with matching requested field, affirmative source clause and ordered values. The only matching question in the 23-case set was AH2-005. Replaying that pair with the same input hashes gave v3 a correct answer (7 to 30 days and 250000 to 1000000 rows). V4 still abstained. No score or latency in the main table includes this follow-up. The full 46 requests were not repeated after this last normalization.

## S4. Retrieval

AH3-002 previously ranked the two defining alert chunks fifth and seventh. For eligible multi-rule questions, the selector now puts matching Rule fields ahead of mentions only when all requested definitions are available. AH2-005 previously ranked the deployment's setting delta seventh. The selector pairs it with the leading deployment matching the named release. Both cases now have the required chunks in the first two positions. Only these two context hashes changed from the previous comparison. The selector uses already ranked, reauthorized candidates for hybrid answer requests without active document context. Raw RRF values are unchanged.

## Method and reproduction

- Local time in Vietnam on 2026-12-13, 02:03:53 to 03:14:06. Base commit `dcde4ca839978fadfbb76e3acd479760d6a78a81` with local modifications. The JSON records dataset hashes, measured file hashes, request IDs and UTC times. The S3 follow-up JSON identifies the later source snapshot. The timeout experiment used the earlier planner and the previous comparison's inputs.
- Ollama 0.40.22, Intel Core 5 120U CPU. `qwen2.5:7b` digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`. `nomic-embed-text:latest` digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`. Generation prompt and schema v2, appeal off, top five, minimum vector score 0.25, verifier timeout 240 seconds, generator timeout 300 seconds, prediction limit 400.
- Local seeded opsbrain_test, in-process FastAPI ASGI requests, real local Ollama. Terminal audits were observed on flush and rolled back. This does not measure network transport or durable audit persistence.
- One attempt per case per planner, alternating v3/v4 and v4/v3. Each planner received 19 hybrid and four vector ACL cases. All 22 pairs that reached the planner had identical ordered source lists and context hashes. AH3-013 stopped before planning. Percentiles use the sorted observation at zero-based index `round((n - 1) * p)` across all 23 requests. The earlier 120-second run also used different validation and ranking, so before/after differences cannot be attributed solely to the planner.
- To run the current code in a fresh process, set `OLLAMA_VERIFIER_TIMEOUT_SECONDS=240` for that process and run `python -m scripts.benchmark_answer_planners docs/evaluation/runs/ANSWER_MODE_M8_S1_S4_replay.json` from the repository root with the seeded local test DB and matching models. Choose an unused output path. This runs the current validator, including the follow-up.
- Verification on isolated PostgreSQL 16 with concurrency and SQLAlchemy warnings treated as errors passed 517 tests before the last S3 adjustment. After the adjustment the full suite passed 519 tests in 146.01 seconds. Both Alembic checks reported no pending upgrade operations. Both temporary containers were stopped.

## Per-case main run

| Case | Expected | v3 | API seconds | v4 | API seconds |
|---|---|---|---:|---|---:|
| AH2-001 | Answer | model_unsupported | 137.965 | answered | 217.158 |
| AH2-002 | Answer | answered | 130.077 | answered | 168.527 |
| AH2-003 | Answer | answered | 183.140 | answered | 153.774 |
| AH2-004 | Answer | answered | 193.803 | answered | 191.797 |
| AH2-005 | Answer | backend_anchor_unsupported | 107.125 | backend_anchor_unsupported | 113.915 |
| AH2-006 | Abstain | model_unsupported | 59.927 | model_unsupported | 51.022 |
| AH2-007 | Abstain | model_unsupported | 86.747 | model_unsupported | 76.905 |
| AH2-008 | Abstain | model_unsupported | 59.587 | model_unsupported | 57.394 |
| AH2-009 | Abstain | model_unsupported | 60.196 | model_unsupported | 69.779 |
| AH2-010 | Abstain | model_unsupported | 51.043 | model_unsupported | 54.401 |
| AH3-001 | Answer | model_unsupported | 72.554 | answered | 116.081 |
| AH3-002 | Answer | backend_acronym | 107.093 | answered | 145.185 |
| AH3-003 | Answer | answered | 108.519 | answered | 118.228 |
| AH3-004 | Answer | answered | 107.199 | answered | 136.091 |
| AH3-005 | Answer | model_unsupported | 79.030 | answered | 150.806 |
| AH3-006 | Answer | answered | 103.194 | answered | 126.230 |
| AH3-007 | Abstain | model_unsupported | 63.329 | model_unsupported | 61.220 |
| AH3-008 | Abstain | model_unsupported | 55.342 | model_unsupported | 55.787 |
| AH3-009 | Abstain | model_unsupported | 71.067 | model_unsupported | 69.949 |
| AH3-010 | Answer | answered | 39.928 | answered | 54.115 |
| AH3-011 | Abstain | model_unsupported | 19.897 | model_unsupported | 17.411 |
| AH3-012 | Answer | answered | 36.041 | answered | 42.320 |
| AH3-013 | Abstain | abstained | 0.016 | abstained | 0.013 |
