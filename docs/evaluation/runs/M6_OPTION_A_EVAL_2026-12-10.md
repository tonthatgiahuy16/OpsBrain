# M6 Option A Fusion Evaluation (ACL-bounded IDF + Symmetric RRF) — 2026-12-10

## 1. Locked-in Option A Specification

Compared against the `F3` benchmark ([M6_FUSION_EXPERIMENT_2026-12-10.md](M6_FUSION_EXPERIMENT_2026-12-10.md)):

- **Stopword removal & tokenization ([full_text_search.py](../../../src/retrieval/full_text_search.py)):** Extract tokens via `[A-Za-z0-9]+(?:[.:_-][A-Za-z0-9]+)*` (`len >= 2`, case-insensitive dedup, drop standalone `or`), then keep only tokens where PostgreSQL `numnode(websearch_to_tsquery('english', token)) > 0`.
- **Counting unit (`df_doc` / `N_doc`):** Document frequency strictly over active, approved, effective, organization-active documents inside `allowed_document_pks`.
- **Smoothed IDF & identifier weighting:** For tokens with `df_doc(t) > 0`:
  `weight(t) = (1.0 + ln((N_doc + 1.0) / (df_doc(t) + 1.0))) * (2.0 if is_identifier_token(t) else 1.0)`
  (`is_identifier_token` = contains `_`, `.`, `-`, `:`, any digit, or `>= 2` uppercase characters). Tokens with `df_doc(t) == 0` get `weight(t) = 0.0`.
- **`min_ratio` (`MIN_IDF_COVERAGE_RATIO = 0.25`):** Denominator is `total_weight = sum(weight(t))` over post-stopword tokens with `df_doc(t) > 0`. Chunks with `matched_weight / total_weight < 0.25` are filtered out; surviving chunks score `matched_weight + 0.05 * ts_rank_cd(search_vector, or_query, 32)`.
- **Symmetric RRF ([hybrid.py](../../../src/retrieval/hybrid.py), [minimal-api.md](../../contracts/minimal-api.md) §12.2.1):** `VECTOR_RRF_WEIGHT = 1.0`, `FTS_RRF_WEIGHT = 1.0`, `RRF_K = 60`. Rank-1–4 FTS-only hits (`1/61..1/64`) beat vector rank 5 (`1/65`), rescuing FTS-only matches even when vector returns `20` candidates.

## 2. Reproducible Commands & Artifacts

- **Datasets:** Dev ([m6_fts_dev_questions.jsonl](../m6_fts_dev_questions.jsonl), `16` cases including `4` `lexical-only`), Option A Eval ([m6_option_a_eval_questions.jsonl](../m6_option_a_eval_questions.jsonl), `16` cases: `OPT-EVAL-001..012` reuse the exact questions from the earlier `m6_fusion_eval_questions.jsonl`; only `OPT-EVAL-013..016` are new lexical cases), M8 ([gold_questions_v2.jsonl](../gold_questions_v2.jsonl), `65` cases). Option A Eval is therefore **not a fully independent holdout**.
- **Raw runs & analyzer:** [analyze_m6_option_a.py](../../../scripts/analyze_m6_option_a.py), [dev_hybrid_option_a_2026-12-10.json](dev_hybrid_option_a_2026-12-10.json), [option_a_eval_vector_2026-12-10.json](option_a_eval_vector_2026-12-10.json), [option_a_eval_hybrid_2026-12-10.json](option_a_eval_hybrid_2026-12-10.json), [hybrid_m8_option_a_check_2026-12-10.json](hybrid_m8_option_a_check_2026-12-10.json).

## 3. Aggregate Comparison (`Dev`, partially reused Eval, `M8`)

| Run | Cases | Doc Recall@5 | Section Recall@5 | AnyHit | CitDoc (proxy) | ACL leaks | Latency mean / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `DEV_HYB_OPT_A` | `16` | `1.0000` (`17/17`) | `0.8261` (`19/23`) | `1.0000` | `0.4667` | `0` | `664.31ms` / `1247.00ms` |
| `EVAL_OPT_A_VECTOR` | `16` | `0.6471` (`11/17`) | `0.6087` (`14/23`) | `0.6667` | `0.2933` | `0` | `502.06ms` / `564.00ms` |
| **`EVAL_OPT_A_HYBRID`** | `16` | **`0.9412` (`16/17`)** | **`0.8696` (`20/23`)** | **`1.0000`** | `0.3733` | **`0`** | `657.19ms` / `792.00ms` |
| `M8_VECTOR` | `65` | `0.8228` (`65/79`) | `0.3980` (`39/98`) | `0.9070` | `0.4837` | `0` | `511.02ms` / `650.00ms` |
| `M8_HYBRID_F3_025` (`F3`) | `65` | `0.8734` (`69/79`) | `0.4490` (`44/98`) | `0.9535` | `0.4930` | `0` | `604.00ms` / `747.00ms` |
| **`M8_HYBRID_OPT_A`** | `65` | `0.8608` (`68/79`) | **`0.5102` (`50/98`)** | `0.9535` | **`0.5116`** | **`0`** | `673.66ms` / `808.00ms` |

## 4. Partially Reused Eval (`16` cases) Per-Category & Lexical-only Details

| Category (`n`) | `Vector` DocR@5 / SecR@5 | `Option A` DocR@5 / SecR@5 | ACL leaks |
| --- | ---: | ---: | ---: |
| `ACL-sensitive` (`2`) | `1.0000` / `1.0000` | `1.0000` / `1.0000` | `0` |
| `exact identifier` (`3`) | `1.0000` / `1.0000` | `1.0000` / `1.0000` | `0` |
| `lexical-only` (`4`) | `0.0000` / `0.0000` | **`1.0000` / `1.0000`** | `0` |
| `multi-hop` (`3`) | `0.6000` / `0.3333` | **`0.8000` / `0.6667`** | `0` |
| `semantic symptom` (`2`) | `1.0000` / `0.6667` | `1.0000` / `0.6667` | `0` |
| `version-sensitive` (`2`) | `1.0000` / `1.0000` | `1.0000` / `1.0000` | `0` |

Rescued `lexical-only` cases on this eval (`OPT-EVAL-013..016`): `OPT-EVAL-013` (`0/1 -> 1/1 doc, 1/1 sec`), `OPT-EVAL-014` (`0/1 -> 1/1 doc, 1/1 sec`), `OPT-EVAL-015` (`0/1 -> 1/1 doc, 1/1 sec`), `OPT-EVAL-016` (`0/1 -> 1/1 doc, 1/1 sec`), plus gains on `OPT-EVAL-007` (`0/2 -> 1/2 doc, 1/2 sec`) and `OPT-EVAL-008` (`1/1, 0/2 -> 1/2 sec`). Zero per-case regressions across all `16` cases.

## 5. M8 Per-Category & Key Case Deltas (`Vector` vs `F3` vs `Option A`)

| Category (`n`) | `Vector` DocR@5 / SecR@5 | `F3 (0.25)` DocR@5 / SecR@5 | `Option A` DocR@5 / SecR@5 | ACL leaks |
| --- | ---: | ---: | ---: | ---: |
| `ACL-sensitive` (`12`) | `0.8000` / `0.5714` | `0.8000` / `0.5714` | `0.8000` / `0.5714` | `0` |
| `exact identifier` (`10`) | `0.8421` / `0.5238` | `0.9474` / `0.6667` | `0.8947` / `0.6667` | `0` |
| `multi-hop` (`10`) | `0.8438` / `0.3636` | `0.8750` / `0.3333` | `0.8438` / **`0.4242`** | `0` |
| `semantic symptom` (`10`) | `0.7000` / `0.3000` | `0.8000` / `0.4000` | `0.8000` / `0.3500` | `0` |
| `version-sensitive` (`10`) | `0.8462` / `0.3529` | `0.8462` / `0.4118` | **`0.9231` / `0.6471`** | `0` |
| `unanswerable` (`13`) | `n/a` | `n/a` | `n/a` | `0` |

- **`GQ-036`:** `vec 3/3 (3/4 sec)` | `F3 3/3 (1/4 sec)` | **`Option A 3/3 (3/4 sec)`** — holds Vector section recall (`3/4`).
- **`GQ-041`:** `vec 1/1 (2/2 sec)` | `F3 1/1 (1/2 sec)` | **`Option A 1/1 (2/2 sec)`** — holds Vector section recall (`2/2`).
- **Additional gains vs `F3` / `Vector`:** `GQ-065` (`F3 1/2 -> Option A 2/2`), `GQ-061` (`2/3(1/3) -> 3/3(2/3)`), `GQ-039` (`1/1(0/1) -> 1/1(1/1)`), `GQ-058` (`3/4(2/4) -> 3/4(3/4)`), `GQ-062` (`2/3(1/3) -> 2/3(2/3)`), `GQ-066` (`1/1(0/2) -> 1/1(1/2)`), `GQ-067` (`1/1(0/2) -> 1/1(1/2)`).
- **Tradeoffs vs `Vector` / `F3`:** `GQ-059` (`4/4 -> 3/4` doc), `GQ-060` (`3/3(1/3) -> 2/3(0/3)`), `GQ-048` (`F3 2/2 -> Option A 1/2`, equal to Vector), `GQ-034` (`F3 2/3(1/3) -> Option A 2/3(0/3)`), `GQ-054` (`F3 1/1(2/2) -> Option A 1/1(1/2)`).

## 6. Verification Scope

- **Static checks:** `git diff --check` passed; `python -m compileall -q src scripts tests` passed.
- **Focused FTS/RRF/ACL/Query API suite (`opsbrain_m8_suite_clean`):** `40 passed in 17.04s` (including API test for FTS-only entry into top-5 with `20` vector candidates, and ACL test verifying unauthorized docs never perturb `N_doc`, `DF`, `IDF`, `rank`, or `score`).
- **Full pytest suite (`opsbrain_m8_suite_clean`):** `331 passed, 5 skipped in 60.04s` (`5` skipped tests require `OPSBRAIN_CONCURRENCY_DATABASE_URL` — **chưa xác minh**).

## 7. Follow-up: bounded candidate transfer and direct F3 comparison

The Option A implementation now computes authorized `N_doc` and per-token `df_doc`
with PostgreSQL aggregates. It applies the IDF coverage threshold, sort and
`LIMIT candidate_k` in SQL before returning candidate rows to Python. The
regression test `test_full_text_search_bounds_candidate_rows_in_database`
observed the old candidate query without `LIMIT` fail and the changed query
pass. This bounds client row transfer; the database still scans eligible rows
to calculate document frequencies. Larger-corpus query cost remains unverified.

- Focused FTS, hybrid, query API, query security and database ACL suite after
  this change: `38 passed in 16.29s`. Full suite on the verified empty
  `opsbrain_m8_suite_clean` database at Alembic head `a7e8f9a0b1c2`:
  `332 passed, 5 skipped in 66.42s`. The five skipped concurrency tests still
  require a separately isolated concurrency DB. An initial full-suite attempt
  was mistakenly pointed at the populated `opsbrain_test` M8 corpus and failed
  18 tests whose fixtures assume an empty database; it did not change the
  corpus, and the clean-DB run above is the applicable result.
- Read-only FTS comparison against the archived Option A runs on
  `gold-eval-org`: all `60` scored top-5 evidence chunks across the 16-case
  Option A Eval and all `247` across M8 retained the same FTS score (tolerance
  `1e-6`). Observed FTS query means were `50.49 ms` and `50.87 ms`, respectively,
  on this corpus; these are not a scale benchmark.
- [Read-only F3/Option A runner](../../../scripts/compare_m6_fusion_readonly.py)
  uses the same Ollama model, ACL allowlist, vector threshold and candidate
  width for both strategies, and opens a `READ ONLY` PostgreSQL transaction.
  On the reused [16-case set](m6_option_a_reused_f3_vs_option_a_readonly_2026-12-10.json),
  F3 reached `14/17` documents and `16/23` sections; Option A reached
  `16/17` documents and `20/23` sections; neither disclosed a forbidden
  document. F3 and Option A top-5 chunk order on the first 12 cases exactly
  matched their archived API runs. This runner measures retrieval only; it
  does not exercise API audits or citation re-authorization.
- A [16-case draft for human review](../m6_option_a_eval_v2_DRAFT.jsonl)
  contains questions with no exact question overlap against the existing
  JSONL datasets. All listed expected sections exist in active DB chunks;
  expected documents are readable and forbidden documents are unreadable for
  the stated principals. The questions and expected evidence have **not**
  been reviewed by Huy. Do not use this draft as independent gold evidence yet.

## 8. Draft revision, freeze, and independent Option A evaluation (`m6_option_a_eval_v2.jsonl`)

The first draft reused targets heavily, and its four purported lexical-only cases were vector rank 1. After review:

- All `"review_status"` draft metadata was removed and the finalized 16-case dataset was frozen at [m6_option_a_eval_v2.jsonl](../m6_option_a_eval_v2.jsonl) (replacing the earlier `_DRAFT` file).
- `OPT2-014` (`row-level`) and `OPT2-015` (`round-trip`) were replaced with authentic technical identifiers (`v5.0.3` and `120s`), both verified absent (`rank = None`) from `vector_top_k(20)` while `vector` returned `20` eligible candidates (`>= QUERY_MIN_VECTOR_SCORE`).
- Zero expected sections are repeated inside the 16 cases. Across prior datasets (`M8`, `Dev`, `Holdout`, and `m6_option_a_eval_questions.jsonl`), zero exact questions overlap; six cases touch a previously seen expected document (`OPT2-007..010`, `014`, `015`) and only two touch a previously seen expected section (`OPT2-007`, `OPT2-008`).
- Both legacy `S1` (`ts_rank_cd` with `OR`) and the current `Option A` IDF `full_text_top_k` rank the expected section `#1` on all four lexical-only cases (`OPT2-013..016`):

| Case | Query target | Vector doc rank(s) (`v_n=20`) | Vector sec rank | Legacy S1 FTS sec rank | Option A IDF FTS sec rank |
| --- | --- | ---: | ---: | ---: | ---: |
| `OPT2-013` | `mart-gate-runner#Architecture and dependencies` (`gate_suite_timeout_seconds`) | 6, 13, 19 | 6 | 1 | 1 |
| `OPT2-014` | `billing-reconciler-dup-webhook-2026-11-11#Mitigation` (`v5.0.3`) | `None` (absent in top-20) | `None` | 1 | 1 |
| `OPT2-015` | `auth-gateway-v3-2-1-2026-11-04#Changes included` (`120s`) | `None` (absent in top-20) | `None` | 1 | 1 |
| `OPT2-016` | `fraud-scoring-engine-v3-1-0-2026-11-20#Summary` (`2026-11-20T14:15:00`) | 18 | 18 | 1 | 1 |

Note: `OPT2-013..016` remain a deliberate adversarial lexical slice (selected from vector top-5 misses), not a random sample of user queries.

### Official Single-Shot Evaluation After Dataset Freeze (`m6_option_a_eval_v2.jsonl`, `16` cases)

- Raw runs: [option_a_eval_v2_vector_2026-12-10.json](option_a_eval_v2_vector_2026-12-10.json), [option_a_eval_v2_hybrid_2026-12-10.json](option_a_eval_v2_hybrid_2026-12-10.json), and read-only comparison [m6_option_a_v2_f3_vs_option_a_readonly_2026-12-10.json](m6_option_a_v2_f3_vs_option_a_readonly_2026-12-10.json).

| Strategy | DocR@5 (`17`) | SecR@5 (`17`) | AnyHit | ACL leaks | Latency mean / p95 | Notes |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `vector` (API) | `0.7059` (`12/17`) | `0.6471` (`11/17`) | `0.6667` | `0` | `617.88ms` / `812ms` | Misses `OPT2-004` sec, `OPT2-010`, and `0/4` `lexical-only` |
| `F3 (S1 + 0.25)` (read-only) | `0.8824` (`15/17`) | `0.7059` (`12/17`) | — | `0` | — | Fails `OPT2-014` (`0/1`), `OPT2-015` (`0/1`), `OPT2-004` (`0/1` sec), `OPT2-007` (`0/2` sec) |
| **`Option A` (API & read-only)** | **`1.0000` (`17/17`)** | **`0.9412` (`16/17`)** | **`1.0000`** | **`0`** | `803.12ms` / `1136ms` | Rescues **`4/4` `lexical-only`** (`1.0000/1.0000`); only retrieval miss is 1 section on `OPT2-007` (`1/2`) |

Per-category (`Option A` vs `Vector` API):
- `exact identifier` (`3`): `1.0000 / 1.0000` vs `1.0000 / 1.0000`
- `semantic symptom` (`3`): `1.0000 / 1.0000` vs `1.0000 / 0.6667` (`OPT2-004` gained section)
- `multi-hop` (`2`): `1.0000 / 0.7500` vs `1.0000 / 1.0000` (`OPT2-007` dropped 1 section; `OPT2-008` held `2/2`)
- `version-sensitive` (`2`): `1.0000 / 1.0000` vs `0.5000 / 0.5000` (`OPT2-010` recovered `0/1 -> 1/1`)
- `ACL-sensitive` (`2`): `1.0000 / 1.0000` vs `1.0000 / 1.0000`, `0` ACL leaks (`OPT2-011` `1/1`; `OPT2-012` returns `abstained=false` with authorized public docs under `evidence_only`, `answerability_abstention_accuracy = 0.5`)
- `lexical-only` (`4`): **`1.0000 / 1.0000`** vs `0.0000 / 0.0000` (API and read-only both match `4/4` doc & section).
