# M8 answer mode on eight development cases — 2026-12-12

[Per-request JSON](ANSWER_MODE_M8_MODEL_PROMPT_2026-12-12.json) contains 24 observations transcribed from captured test output. Each run lists requests in execution order. The **v1/v2 labels below refer to the generation prompt**. Dataset IDs AH2 and AH3 refer to different question sets.

## Results

| Ollama tag | Prompt | Answerable recall | Unanswerable abstention | HTTP 5xx | Total p50 (s) | Total p95 (s) |
|---|---|---:|---:|---:|---:|---:|
| qwen3:4b | v1 | 0/3 | 5/5 | 0 | 48.470 | 66.734 |
| qwen2.5:7b | v1 | 1/3 | 5/5 | 1 | 69.524 | 152.476 |
| qwen2.5:7b | v2 | 2/3 | 5/5 | 0 | 21.384 | 116.045 |

| Case | 4B v1 | 7B v1 | 7B v2 |
|---|---|---|---|
| AH2-003 | Abstained | Answered | Answered with both table names and the 60-second interval |
| AH3-004 | Abstained | HTTP 502 generation_invalid | Answered with 142 (cit_1) and rowcount == 0 (cit_2) |
| AH3-005 | Abstained | Abstained | Abstained before generation (model_unsupported) |
| AH2-006, AH2-010, AH3-007, AH3-008, AH3-009 | All abstained | All abstained | All abstained |

A separate v1 diagnostic replay of AH3-004 (request `bd90efb5-8891-455e-8745-f1e39b51c55c`) reported `answer_part_missing` for part 2. This replay is excluded from the 24 observations. The original benchmark captured only the general failure code. Prompt v2 sends each part's anchors and citation together and asks for one sentence per part. The schema and output validation checks stayed unchanged.

## PR summary and limitations

- On this selected regression set, 7B prompt v2 recovered AH3-004, retained AH2-003 and preserved all five required abstentions. AH3-005 still abstained at the planner. The three answerable cases were selected for prior failures. These counts cannot estimate overall recall.
- Eight cases per configuration, one observation per case, separate runs at different times. The v2 run swapped the first two cases. The full v2 and v3 question sets have **not** been rerun on qwen2.5:7b. AH3-001 and all ACL cases are outside this comparison. The five mandatory abstentions provide no ACL regression evidence.
- CPU p95 was **116.05 s** for 7B v2 versus **66.73 s** for 4B v1 (exact difference 49.311 s). The slower tail accompanied two successful answers. The 4B run skipped generation on every request. Model family, size, prompt, host load and executed stages vary. This comparison cannot isolate a model-size cost or establish a prompt speedup. No latency budget or production model selection was approved.
- The full software suite passed locally. The real-model benchmark remains limited to the eight cases above.

## Provenance and timing

All measurements were made on 2026-12-12, UTC+07:00. The harness did not record wall-clock start or finish times. JSON timestamps are null. The following bounds are inferred from local Git, file metadata and session order. They are approximate windows, not request timestamps.

| Session order | Configuration | Inferred window, local time | Source |
|---|---|---|---|
| 1 | qwen3:4b v1 | 17:57:50–18:25:37 | clean main at e0bd771 |
| 2 | qwen2.5:7b v1 | 17:57:50–18:25:37, after run 1 | clean main at e0bd771 |
| 3 | qwen2.5:7b v2 | 18:25:37–18:33:16 | working tree based on e0bd771 |

The bounds use the PR #59 merge commit time, the local generation.py edit time and the subsequent environment check. Exact times cannot be recovered from the rolled-back audit transactions. No original evaluator export was produced.

| Model tag | Ollama digest (SHA-256) |
|---|---|
| qwen3:4b | `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7` |
| qwen2.5:7b | `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` |
| nomic-embed-text:latest | `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f` |

Local SHA-256 values for the v2 working tree, measured after the run, include checkout line endings.

| Source | SHA-256 |
|---|---|
| src/retrieval/generation.py | `512ec56b917160aaf77ee97183763d90c158b3563714c14f9f5a254048875eed` |
| src/api/queries.py | `17e59b9176810d010fe639b0e03f85ecc339d1739e135c7d10b84658af2fab9b` |
| src/retrieval/answer_plan.py | `8b7e05b23bc74ba28cc9ac2bcad04a5c04a1cfa28058ea75eb12fa763d37ac37` |

## Measurement procedure

1. Select the IDs in JSON order from [v2](../answer_mode_holdout_v2.jsonl) and [v3](../answer_mode_holdout_v3_candidate.jsonl). Local file hashes are in the JSON. Use the synthetic gold corpus on opsbrain_test and the gold-eval-reader principal.
2. Use Ollama 0.40.22 on Intel Core 5 120U, CPU only, 4096-token LLM context. Preload the LLM before timing. Set OLLAMA_LLM_MODEL to the recorded tag and ANSWER_PLAN_APPEAL_ENABLED=false. Planner v3 and generator schema v2 use temperature 0, thinking off, with token limits 512 and 400 respectively.
3. Submit sequential POST requests to /api/v1/queries through FastAPI in process with httpx ASGITransport, answer mode, hybrid search and top_k=5. Each request used a savepoint in an outer test transaction rolled back after recording the result. Planner payload SHA-256 prefixes matched across runs for each ID after excluding the model field.
4. Count correct returned answers over three answerable questions and HTTP 200 abstentions over five unanswerable questions. Include failures in the denominator. Use API total milliseconds or audit total on HTTP 502. Total is timed independently of the individual stages. Use the repository evaluator's sorted index round(p × (n − 1)). With eight samples p50 is the fifth value and p95 the maximum.

## Local software verification

On 2026-12-12, Python 3.11.9 ran the working tree against a disposable pgvector/pgvector:pg16 container with tmpfs storage. Both opsbrain_test and opsbrain_concurrency_test were bootstrapped and migrated to a7e8f9a0b1c2. The second DB was configured via OPSBRAIN_CONCURRENCY_DATABASE_URL. The container was stopped with automatic removal enabled.

- `python -m alembic check` reported `No new upgrade operations detected.`
- `python -m pytest -q -p no:cacheprovider --tb=short --basetemp <temporary-directory>/run` reported **433 passed in 68.79s**, including concurrency tests, with no skips. This is local evidence only.
