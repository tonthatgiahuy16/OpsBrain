# V2 planner error diagnosis — 2026-12-12

## Follow-up with length and numeric classifications

Three direct HTTP POSTs to `/api/v1/queries` used the original v2 questions with `gold-eval-reader`, `answer`, `hybrid`, and `top_k=5` on `opsbrain_test`. Each response echoed its unique request ID, used to match the audit event. Ollama 0.40.22 ran `qwen3:4b` with planner prompt v1, temperature 0, num_predict 256 and `nomic-embed-text` for retrieval. Planner source SHA-256 was `a65cb788423ddf231ca182597b13aa9f027b83ee9139826928010d65d000a766`.

| Request ID | Audit error_detail | Verifier (ms) | Total (ms) |
| --- | --- | ---: | ---: |
| plan-1212-b67a-AH2-002 | `answer_plan_invalid_anchor_short_numeric` | 65332 | 67237 |
| plan-1212-b67a-AH2-004 | `answer_plan_invalid_truncated` | 73169 | 73751 |
| plan-1212-b67a-AH2-007 | `answer_plan_invalid_anchor_short_numeric` | 42716 | 43529 |

All three returned HTTP 502 `generation_invalid` before generation. For 002 and 007 the failing anchor contained one or two decimal digits after trimming. Neither triggered `answer_plan_invalid_anchor_empty`. The exact value and part are unknown. The first rejected anchor on 007 does not establish support for the remaining clause. For 004 Ollama reported `done_reason=length` before JSON decoding. These observations apply to this run only.

## Scope and provenance

Only `AH2-002`, `AH2-004`, and `AH2-007` were rerun through the live `POST /api/v1/queries` endpoint using `scripts/evaluate_answer_mode.py`, `hybrid`, `top_k=5`, and the existing synthetic `opsbrain_test` corpus. V2 is development/regression data; this is not a new holdout. The temporary JSONL copied the three original lines unchanged and had SHA-256 `33db3571704d47a40878d50614fd53086564395dc26afd9ab5070cda41664c8`. The full frozen v2 file was not edited.

- [Three-case evaluator output](ANSWER_MODE_HOLDOUT_V2_PLAN_DIAG_2026-12-12.json): 4,925 bytes, SHA-256 `f3b7de94938435939dcc61c13119a0012296eb3574e9f1059970ebe4ba0d7a5e`; completed `2026-12-12T06:29:10Z` (`13:29` Asia/Saigon).
- Current uncommitted workspace at `HEAD 8d29a51`; source SHA-256 at the three-case run: `answer_plan.py` `0446e8cc4512f1d484c9b7d71805ec92ccba2cd4e0e4515bd9fd53642ed3ffe0`; `queries.py` `3e1db564c30355f1f3b0a76ecbadc9f49a00be89ef1b45d3ebdf7bde8513aad9`.
- The evaluator's `--split holdout` is only its CLI label. The run's `dataset_version` marks it as a development diagnostic. The HTTP response exposes only `generation_invalid`; safe classification codes were read separately from the three latest `query.failed` audit events in sequential request order. Neither raw run nor audit contains the model's text, question, or evidence excerpt.
- The evaluator outputs had their temporary absolute `dataset` paths normalized to basenames before saving in the repo. All case results, timestamps, metrics, and `dataset_sha256` values remain unchanged.

| Case | HTTP | Audit `error_detail` | Verifier latency | What the code establishes |
| --- | --- | --- | ---: | --- |
| AH2-002 | `502 generation_invalid` | `answer_plan_invalid_anchor_short` | 64.2 s | Planner marked a part supported, but its anchor was fewer than three characters. The expected answer includes `13`, which may be the short anchor, but the model text was intentionally not logged, so that exact value is unconfirmed. |
| AH2-004 | `502 generation_invalid` | `answer_plan_invalid_response_json` | 77.9 s | At this first rerun, the parser grouped invalid envelope JSON, a missing/wrong-type `response` field, and invalid model JSON under one code. `_parse_plan` was not reached. The focused follow-up below narrows this down. |
| AH2-007 | `502 generation_invalid` | `answer_plan_invalid_anchor_short` | 46.0 s | Planner marked a part supported despite this unanswerable question, then returned an anchor shorter than three characters. The exact anchor and why the model selected it are unconfirmed without a separate model-output capture. |

The three `502` errors were reproduced, and the codes identify two distinct failure paths: strict anchor length validation (two cases) and response JSON parsing (one case). They describe this rerun; the older v2 regression run stored only generic `answer_plan_invalid`, so its exact subcauses cannot be proven retroactively. Code now restricts audit details to fixed classification strings; no model output is written. Focused parser/API tests: **14 passed, 9 deselected** on an isolated PostgreSQL `tmpfs` test database.

## Focused JSON follow-up for AH2-004

The `response_json` category above grouped envelope, missing-field, and model JSON parse failures. The parser was refined to distinguish them, then **only AH2-004** was rerun. [Follow-up evaluator output](ANSWER_MODE_HOLDOUT_V2_004_JSON_DIAG_2026-12-12.json): 2,703 bytes, SHA-256 `0513ffff9fdd48a7fce89284f1e32c8fb9327cd71a54dd9895bb5f9b3cae6684`; completed `2026-12-12T06:32:47Z` (`13:32` Asia/Saigon). The one-line temporary subset SHA-256 was `a883320792aead82da06a0397df0fe527299881128f82c404f71dd274d9e8d9e`. Source SHA-256: `answer_plan.py` `b5c996eca24c86945c580b0c89ed0e1d704b81b5d8ba2c37de92be3a96c985fe`; `queries.py` unchanged.

AH2-004 again returned `502 generation_invalid`; audit recorded **`answer_plan_invalid_model_json`** after 58.8 s in verifier. The Ollama HTTP envelope had a string `response` field, but that string could not be parsed as JSON. No model text was persisted. This identifies the failure path in the follow-up run; model output is nondeterministic, so it does not prove the exact bytes or subcause of the earlier run. Parser tests after this refinement: **17 passed** locally.
