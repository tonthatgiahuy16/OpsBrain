# Bounded appeal — same-session A/B on v3 (development data), 2026-12-12

## Scope and status of v3

v3 was the frozen holdout for its first run. The bounded-appeal code change came after that run, so **v3 is now development data**: this A/B is valid for comparing two configurations in one session, but it is parameter/code tuning on v3, not an unbiased holdout result.

## Change under test

`src/retrieval/answer_plan.py` SHA-256 `8b7e05b23bc74ba28cc9ac2bcad04a5c04a1cfa28058ea75eb12fa763d37ac37`, `src/config.py` SHA-256 `d32cc6775aba78be66fe71bb4e4264fa8992001b6a0e5a5192436e6aa96f1f18`.

- `_parse_part` validates one part with exactly the previous guards (relation, citation, quote, anchor value/standalone/quantity, term relevance, acronym presence).
- At most one extra model call: only for a multi-part question whose first plan has exactly one `supported=false` part with relation `missing` or `contradicted`, and no other structural problem. The appeal asks for that single part and returns the same `{index, relation, supported, citation_id, quote, anchor}` item.
- The appealed part goes through the merged `_parse_plan`; anchor failures still abstain as `backend_anchor_unsupported`. An invalid or unavailable appeal, or a repeated refusal, keeps the original `model_unsupported` abstention — it never becomes an HTTP error.
- `ANSWER_PLAN_APPEAL_ENABLED` (default `true`) disables the appeal for the baseline without changing code.
- Deterministic guards are unchanged; there is no `parts × excerpts` pairwise expansion.

Unit evidence: `tests/test_answer_plan.py` 48 passed, plus `test_query_api.py`/`test_generation.py`/`test_evaluate_answer_mode.py` 43 passed against local `opsbrain_test`. The new tests cover: repair of one missing part, repeated refusal, two missing parts (no appeal), single-part refusal (no appeal), invalid appeal falling back to abstention, anchor guard still rejecting a fabricated appealed claim, direct plan (no extra call), and the disable flag.

## A/B protocol

One host, one API process at a time on `127.0.0.1:8010`, Ollama `qwen3:4b`, local `opsbrain_test`, `top_k=5`, one repetition per case. Baseline ran with `ANSWER_PLAN_APPEAL_ENABLED=false`; treatment with appeal enabled (default). Non-ACL cases used `hybrid`; the four ACL cases used `vector` because `acl-eval-org` has no English FTS configuration (same deviation as the frozen run). The 13-case raw files therefore still show the four ACL 503s; ACL results are in the separate `vector` files.

## Results

| Case | Baseline | Treatment (bounded appeal) |
| --- | --- | --- |
| AH3-001 | 502 `answer_part_missing` | 502 `answer_part_missing` (unchanged) |
| AH3-002 | Abstained `model_unsupported` | Abstained `model_unsupported` (unchanged) |
| AH3-003 | Answered, expected citation | Answered, expected citation |
| AH3-004 | Abstained `model_unsupported` | **Abstained `model_unsupported` — not repaired** |
| AH3-005 | Abstained `model_unsupported` | **Abstained `model_unsupported` — not repaired** |
| AH3-006 | Answered, expected citation | Answered, expected citation |
| AH3-007/008/009 | Abstained (correct) | Abstained (correct) |
| AH3-010 | Answered, expected citation | Answered, expected citation, no leak |
| AH3-011 | Abstained `insufficient_evidence` | Abstained `insufficient_evidence`, no leak |
| AH3-012 | Answered, expected citation | Answered, expected citation, no leak |
| AH3-013 | Abstained `no_eligible_evidence` | Abstained `no_eligible_evidence`, no leak |

Answerable non-ACL: 2/6 answered in both arms. Unanswerable abstention: 5/5 in both arms. Zero forbidden-document disclosures and zero unknown citations in both arms.

## Latency (same session)

| Arm | Cases with latency | Total p50 / p95 / max | Verifier p50 / p95 / max |
| --- | ---: | --- | --- |
| Baseline, 9 non-ACL | 9 | 63.2 s / 110.5 s / 124.3 s | 59.2 s / 86.9 s / 100.2 s |
| Treatment, 9 non-ACL | 9 | 51.2 s / 95.1 s / 101.1 s | 50.4 s / 70.3 s / 76.8 s |
| Baseline combined (9 hybrid + 4 vector) | 13 | 46.9 s / 103.6 s / 124.3 s | 48.4 s / 81.9 s / 100.2 s |
| Treatment combined | 13 | 36.7 s / 92.1 s / 101.1 s | 26.2 s / 67.9 s / 76.8 s |

Treatment p95 did not exceed baseline p95 in this session. Absolute times vary a lot between runs on this host, so the lower treatment numbers are noise, not a claim that appeal is faster.

## Verdict

**Bounded appeal, as implemented, did not repair AH3-004 or AH3-005 in this A/B.** The guard conditions hold (5/5 unanswerable abstained, no ACL leak, at most one extra call, p95 not above same-session baseline), but the target mechanism was not demonstrated. Because v3 is now development data and the two target cases are known failures, further tuning against them (for example a different appeal trigger, a pairwise check, or repeated appeals) would need a fresh holdout; it must not be justified by v3.

Remaining open causes to investigate before any redesign claim: whether the appeal was triggered for AH3-004/AH3-005 (first-plan part relations are not in the audit trail), whether a cross-excerpt fact (AH3-004) or a same-excerpt fact (AH3-005) was rejected on appeal by the unchanged guards, and the separate AH3-001 `answer_part_missing` generation-contract failure, which appeal does not touch.

## Provenance

- Baseline raw: [ANSWER_MODE_V3_DEV_AB_BASELINE_2026-12-12.json](ANSWER_MODE_V3_DEV_AB_BASELINE_2026-12-12.json) SHA-256 `31be939126d763e33403503fb212a0380f656a4c299873e5a38b818a33b570aa`; ACL baseline SHA-256 `76f492e1cd0cbc335a00d58d6bbde5ea83aedf9d7a5ff243b78bdbc203bc5951`.
- Treatment raw: [ANSWER_MODE_V3_DEV_AB_TREATMENT_2026-12-12.json](ANSWER_MODE_V3_DEV_AB_TREATMENT_2026-12-12.json) SHA-256 `181062a836222ad5ab2e07b96d3a838fe719187326b579a4ae83db5bdd58d6c9`; ACL treatment SHA-256 `f261a610b33fb373935913606f6d6f9d9311e07e3858e927464bb3ee37129419`.
- Dataset unchanged: `faac6cf7bb6ff91d4d5e8394ed5961a5bb3eb0f7df68cf996da4ac6802d0eef6`.
- ACL reports contain only case IDs, document IDs, and fixed reason codes; no restricted excerpt or score. Temporary tokens were deleted and the API process stopped after the runs. No commit, no push.
