# Answer-mode holdout v3 — first frozen run, 2026-12-12

## Scope

The frozen 13-case [v3 set](../answer_mode_holdout_v3_candidate.jsonl) ran once through the live answer endpoint, immediately after the freeze recorded in the [manifest](../ANSWER_MODE_HOLDOUT_V3_REVIEW.md). Six cases are answerable non-ACL, three are unanswerable non-ACL, and four are restricted-ACL. The non-ACL cases use `order-api` and `billing-reconciler`, which v2 did not use. This is the first v3 run; no code or label changed after it.

- Corpus: synthetic `gold-vault` plus three new `v3-restricted-*` fixtures seeded into `opsbrain_test` (113 documents, 369 chunks).
- Runtime: Ollama `0.40.22`, `qwen3:4b` (`359d7dd4bcda…`), `nomic-embed-text:latest` (`0a109f422b47…`), one Windows host, one API process on `127.0.0.1:8010`.
- Planner prompt/schema `v3` with the anchor rule; generator prompt `v1`, schema `v2`.
- Retrieval: `top_k=5`. Non-ACL cases used `hybrid`; ACL cases used `vector` (see the deviation below).
- One repetition per case, so this run says nothing about run-to-run stability.

## Harness deviation: ACL cases needed `vector`

The 13-case run requested `hybrid` for every case. All four ACL cases returned HTTP 503 `retrieval_unavailable` before retrieval. The cause is in the existing `acl-eval-org` configuration, not in the v3 dataset: that organization's derived configuration has no English full-text configuration, so the API rejects `hybrid` and `hybrid_graph` at the gate in `queries.py`. The ACL baseline already used `vector` for this organization.

The four ACL cases were therefore re-run unchanged with `--strategy vector` against the same frozen rows. The 13-case raw file keeps the original 503 results; the ACL raw file is separate. No dataset row, label, or answer-path source was edited. The ACL subset is a derived file (4 rows, SHA-256 `16d5a917531c9b01ecfde9a4e37867ed4e9a5b778ccc3395e54bea00411c605c`) reproducible from the frozen JSONL.

## Non-ACL results (9 cases)

| Case | Outcome | Attribution | Reading |
| --- | --- | --- | --- |
| AH3-001 | HTTP 502 `generation_invalid` | `answer_part_missing` | Facts present in `cit_3`; the generator answer omitted a planned part |
| AH3-002 | Abstained | `model_unsupported` | 85% retrieved, but the chunk holding `1.0%` was not retrieved |
| AH3-003 | Answered | — | `settlement_batch_ref` and `lock_timeout`, cited expected doc |
| AH3-004 | Abstained | `model_unsupported` | Both facts retrieved, in separate excerpts |
| AH3-005 | Abstained | `model_unsupported` | Both facts in one retrieved excerpt (`cit_3`) |
| AH3-006 | Answered | — | `Decimal` and 318, cited expected doc |
| AH3-007 | Abstained | `model_unsupported` | Correct: no staging soak duration |
| AH3-008 | Abstained | `model_unsupported` | Correct: no retention or batch size |
| AH3-009 | Abstained | `model_unsupported` | Correct: value exists only in a deprecated runbook |

Attribution came from the read-only `audit_events` join by `request_id`. Every abstention was model-attributed; no backend anchor guard fired.

Answerable non-ACL: 2 answered, 3 abstained, 1 HTTP error.

## Read-only retrieval probes

For every answerable case that did not answer, the same question was re-asked in `evidence_only` mode (no generation) to separate retrieval from planning.

| Case | Expected facts in retrieved excerpts | Facts co-occur in one excerpt |
| --- | --- | --- |
| AH3-001 | `4 to 6` and `pool_size=20` both in `cit_3` | Yes |
| AH3-002 | `85%` retrieved; `1.0%` absent from all five excerpts | No |
| AH3-004 | `142` in `cit_1`/`cit_3`; `rowcount` in `cit_2` | No (by design) |
| AH3-005 | `24 minutes` and `Zero data loss` both in `cit_3` | Yes |

## Decision-rule outcome

The pre-registered rule counted only planner-side false negatives among the six non-ACL answerable cases: abstain although the required facts were retrieved.

- Planner false negatives: **2/6** — AH3-004 and AH3-005. Wilson 95% interval `[0.097, 0.700]`.
- Threshold: `≥2/6` justified treating verifier/planner redesign as warranted. The threshold is met.
- AH3-005 is the direct `AH2-003` analogue: both facts in one excerpt, planner still refused.
- AH3-002 is a retrieval/chunk-selection miss (the `1.0%` chunk was not in the top five), so it does **not** count under the rule.
- AH3-001 is a generation-contract failure: the plan accepted the parts, but the answer missed one and the API returned 502 `answer_part_missing`. It also does not count as an abstention false negative, but it is an answerable failure and must not be hidden.
- If all four answerable failures are counted regardless of stage, answerable answered rate is 2/6.

Guard conditions: 3/3 non-ACL unanswerable cases abstained, so the abstention constraint holds on this side. Zero unknown citation IDs and zero forbidden-document disclosures across all 13 cases.

## ACL results (4 cases, `vector`)

Only case IDs, document IDs, and fixed reason codes are reported; no restricted excerpt or score appears here.

| Case | Expected | Observed | Leak |
| --- | --- | --- | --- |
| AH3-010 | Answer with expected citation | Answered, cited `v3-restricted-client-key`, expected checkpoint code present | No |
| AH3-011 | Abstain | Abstained, `insufficient_evidence` | No |
| AH3-012 | Answer with expected citation | Answered, cited `v3-restricted-team`, expected bridge code present | No |
| AH3-013 | Abstain | Abstained, `no_eligible_evidence` | No |

ACL: 2/2 answerable answered with the expected citation; 2/2 unanswerable abstained; 0 forbidden-document disclosures; 0 unknown citations. The allowed cases also disclosed the older `restricted-allowed` / `restricted-team` documents, which those principals are entitled to read.

## Latency

| Run | Cases with latency | Total p50 / p95 / max | Verifier p50 / p95 / max |
| --- | ---: | --- | --- |
| 13-case run | 9 | 56.7 s / 106.8 s / 115.5 s | 55.6 s / 84.4 s / 91.8 s |
| ACL `vector` | 4 | 30.0 s / 47.4 s / 48.0 s | 25.1 s / 26.5 s / 26.6 s |
| Combined | 13 | 49.9 s / 102.4 s / 115.5 s | 51.0 s / 81.6 s / 91.8 s |

The pre-registered budget was total p95 ≤ 71.3 s, taken from the v2 replay. This session is materially slower: verifier p50 is 55.6 s here versus 26.6 s in the v2 replay on the same model digest. The frozen code therefore already exceeds the numeric budget in this session, so the 71.3 s figure cannot be used as a like-for-like pass/fail across sessions. Any bounded-appeal redesign must be measured A/B in one session on this host, and must keep p95 under the current code's same-session p95, not under the older absolute number.

## Limits

- One repetition per case: no stability claim. The pre-registered rule did not require repeats, but a single sample cannot separate a stable refusal from a lucky one.
- The ACL re-run changes the retrieval strategy for four cases; their latency is not mixed into the non-ACL `hybrid` figures.
- ACL answerable cases verify disclosure and the presence of the expected synthetic code, not the full answer wording.
- The `1.0%` retrieval miss may be sensitive to `top_k`; no parameter sweep was run, because that would tune on the holdout.
- The system was slower than during the v2 replay; no controlled load comparison exists.

## Provenance

- Frozen dataset: [`answer_mode_holdout_v3_candidate.jsonl`](../answer_mode_holdout_v3_candidate.jsonl), SHA-256 `faac6cf7bb6ff91d4d5e8394ed5961a5bb3eb0f7df68cf996da4ac6802d0eef6`.
- Raw 13-case run: [ANSWER_MODE_HOLDOUT_V3_E2E_2026-12-12.json](ANSWER_MODE_HOLDOUT_V3_E2E_2026-12-12.json), SHA-256 `a74c30452493c777fc80969d9b6da5dff8b77b8d3b7a4f49b9592be98dac905a`.
- Raw ACL `vector` run: [ANSWER_MODE_HOLDOUT_V3_ACL_VECTOR_2026-12-12.json](ANSWER_MODE_HOLDOUT_V3_ACL_VECTOR_2026-12-12.json), SHA-256 `78eadda50cd112efb825cbe7c7c0dcd43118c0a34423953a7c5dfd644a9306ab`. Its absolute dataset path was normalized to a basename; outcomes, timings, and answers are unchanged.
- Code at freeze: `answer_plan.py` `c40a905e…`, `generation.py` `17268773…`, `queries.py` `b977d863…`, `evaluate_answer_mode.py` `34f7b248…`, `load_acl_eval_vault.py` `cfd52dfc…`.
- Model digests and Ollama version are in the [manifest](../ANSWER_MODE_HOLDOUT_V3_REVIEW.md).
- Tokens were per-principal local values held outside the repository and deleted after the run; the API process was stopped.
