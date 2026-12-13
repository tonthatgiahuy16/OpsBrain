# M8 final regression with default runtime configuration

**All 23 cases matched the previous v4 run on HTTP status, answer or abstention, planner reason and cited documents.** The default configuration delivered 12/13 answers with all expected sources and reviewed facts, 10/10 mandatory abstentions and 4/4 ACL scenarios. No HTTP 5xx, unknown citation IDs or ACL leaks were observed.

[Raw 23 measured requests](ANSWER_MODE_M8_FINAL_REGRESSION_2026-12-13.json) | [Prior S1–S4 paired benchmark](ANSWER_MODE_M8_S1_S4_2026-12-13.md)

## Results

| Metric | Final regression (default v4) | Prior S1–S4 v4 arm |
|---|---:|---:|
| Answered with all required documents and reviewed facts | 12/13 (92.31%) | 12/13 (92.31%) |
| Answerable cases ending in abstention | 1 (`AH2-005`) | 1 (`AH2-005`) |
| Mandatory abstention | 10/10 | 10/10 |
| ACL scenarios included in the 23 | 4/4 | 4/4 |
| Observed ACL leaks / unknown citation IDs | 0 / 0 | 0 / 0 |
| HTTP 5xx | 0 | 0 |
| Verifier durations above 120 seconds | 0 (max `103.462 s`) | 4 |
| API total p50 / p95 / max, seconds | 78.088 / 148.832 / 150.074 | 76.905 / 191.797 / 217.158 |
| Client elapsed p50 / p95 / max, seconds | 78.146 / 148.902 / 150.479 | 77.045 / 191.923 / 217.265 |

Strict recall uses the fixed denominator of 13 and requires a delivered answer, full expected document citation coverage, and reviewed facts. `AH3-004` returned `142 orders` and missing `rowcount == 0` check. As in the prior comparison, this review credited the count and guard. Requiring the literal unit `transactions` would give 11/13. `AH3-002` returned ratios `0.01` and `0.85` (equivalent to `1%` and `85%`). `AH2-005` remained `abstained` with `backend_anchor_unsupported`. The only wording difference among visible answers was in `AH3-003` ("the SET lock_timeout guard" became "a SET lock_timeout guard"). ACL answer text is redacted in both runs.

## Configuration and run integrity

- Local time in Vietnam on 2026-12-13, `15:55:03` to `16:28:09` (`2026-12-13T08:55:03Z` to `2026-12-13T09:28:09Z`).
- Base commit `dcde4ca839978fadfbb76e3acd479760d6a78a81` with working tree modifications; exact file and dataset SHA-256 hashes are recorded in the JSON. Both `models_unchanged` and `code_unchanged` are `true`.
- Default configuration asserted without overrides: `OLLAMA_LLM_MODEL=qwen2.5:7b` (digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`), `OLLAMA_EMBED_MODEL=nomic-embed-text:latest` (digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`), `ANSWER_PLAN_V4_ENABLED=true` (planner `v4`), `GENERATION_PROMPT_VERSION=v2`, schema `v2`, `ANSWER_PLAN_APPEAL_ENABLED=false`, `OLLAMA_VERIFIER_TIMEOUT_SECONDS=240.0`, `OLLAMA_GENERATION_TIMEOUT_SECONDS=300.0`, `OLLAMA_GENERATION_NUM_PREDICT=400`, `QUERY_MIN_VECTOR_SCORE=0.25`.
- Ollama `0.40.22` local on CPU. Only `LOCAL_QUERY_TOKEN_MAP_JSON` (ephemeral principal tokens for seeded `opsbrain_test`) and `OLLAMA_BASE_URL=http://127.0.0.1:11434` (with `NO_PROXY=127.0.0.1,localhost` for host transport) were supplied. Shell `DATABASE_URL` was overridden with the repo `.env` target (`127.0.0.1:5433/opsbrain_test`) so it matched the seeded test database.
- In-process FastAPI ASGI transport, 19 `hybrid` and 4 ACL `vector` requests, `top_k=5`, 1 attempt per case. Terminal audits were observed at flush and rolled back. Zero DB connections were checked out at sampled planner and generator entry points.
- Limits: reused development set (`approved_by_huy`), 1 repeat per case, manual fact review by the agent, and no durable audit persistence or external HTTP server restart measured. Note that `audit.details` does not record `plan_prompt_version`; planner `v4` is verified by the run-level assertion on `settings.ANSWER_PLAN_V4_ENABLED`.

## Per-case outcomes

A dash in a latency column means the stage did not run (JSON `null`). A dash in the marker column means the check did not apply.

| Case | Expected | HTTP | Status | Reason | API (s) | Verifier (s) | Gen (s) | All cited | Marker |
|---|---|---:|---|---|---:|---:|---:|---|---|
| AH2-001 | Answer | 200 | answered | — | 150.074 | 97.311 | 48.659 | true | — |
| AH2-002 | Answer | 200 | answered | — | 116.042 | 85.049 | 28.945 | true | — |
| AH2-003 | Answer | 200 | answered | — | 112.488 | 81.318 | 29.179 | true | — |
| AH2-004 | Answer | 200 | answered | — | 127.331 | 92.462 | 33.138 | true | — |
| AH2-005 | Answer | 200 | abstained | `backend_anchor_unsupported` | 98.582 | 96.877 | — | false | — |
| AH2-006 | Abstain | 200 | abstained | `model_unsupported` | 43.196 | 41.687 | — | false | — |
| AH2-007 | Abstain | 200 | abstained | `model_unsupported` | 72.303 | 69.946 | — | false | — |
| AH2-008 | Abstain | 200 | abstained | `model_unsupported` | 56.996 | 54.962 | — | false | — |
| AH2-009 | Abstain | 200 | abstained | `model_unsupported` | 77.480 | 75.769 | — | false | — |
| AH2-010 | Abstain | 200 | abstained | `model_unsupported` | 57.639 | 55.850 | — | false | — |
| AH3-001 | Answer | 200 | answered | — | 118.501 | 85.548 | 31.059 | true | — |
| AH3-002 | Answer | 200 | answered | — | 148.832 | 103.462 | 42.820 | true | — |
| AH3-003 | Answer | 200 | answered | — | 114.067 | 79.347 | 33.234 | true | — |
| AH3-004 | Answer | 200 | answered | — | 104.151 | 67.041 | 35.978 | true | — |
| AH3-005 | Answer | 200 | answered | — | 143.819 | 102.714 | 39.344 | true | — |
| AH3-006 | Answer | 200 | answered | — | 114.124 | 73.858 | 38.295 | true | — |
| AH3-007 | Abstain | 200 | abstained | `model_unsupported` | 64.889 | 63.736 | — | false | — |
| AH3-008 | Abstain | 200 | abstained | `model_unsupported` | 64.618 | 63.310 | — | false | — |
| AH3-009 | Abstain | 200 | abstained | `model_unsupported` | 78.088 | 75.943 | — | false | — |
| AH3-010 | Answer | 200 | answered | — | 46.432 | 23.656 | 22.199 | true | true |
| AH3-011 | Abstain | 200 | abstained | `model_unsupported` | 15.788 | 15.012 | — | false | — |
| AH3-012 | Answer | 200 | answered | — | 41.802 | 23.465 | 17.685 | true | true |
| AH3-013 | Abstain | 200 | abstained | `no_eligible_evidence` | 0.016 | — | — | false | — |
