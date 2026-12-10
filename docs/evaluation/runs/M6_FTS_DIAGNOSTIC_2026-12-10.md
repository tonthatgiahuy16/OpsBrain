# M6 Full-Text Search Diagnostic and Dev/Holdout Experiment — 2026-12-10

## 1. Scope and Isolation

- **M8 baseline unchanged:** [gold_questions_v2.jsonl](../gold_questions_v2.jsonl) and raw M8 runs remain untouched.
- **Adopted candidate (`S1`):** After the FTS-only Dev/Holdout comparison below, `S1` (OR-tokenized `websearch_to_tsquery('english', ...)` with `ts_rank_cd(..., 32)`) was implemented in [full_text_search.py](../../../src/retrieval/full_text_search.py) (`build_full_text_query`) and recorded in [minimal-api.md](../../contracts/minimal-api.md) §12.2.1.
- **Corpus and configuration verified in PostgreSQL (`opsbrain_test` / `gold-eval-org`):** 107 documents (99 active indexed, 8 deprecated/revoked excluded), 363 `chunks`, 363 `chunk_full_text_indexes` (`english`), `candidate_k = 20`, `top_k = 5`.
- **Reproducible runner:** [run_m6_fts_experiment.py](../../../scripts/run_m6_fts_experiment.py).

## 2. Reproducing M8's `1/65` Full-Text Score Observation

Querying PostgreSQL directly against `gold-eval-org` with the exact principal ACLs and [hybrid_m8_gold_v2_2026-12-10_rerun.json](hybrid_m8_gold_v2_2026-12-10_rerun.json):

- **Pre-fusion FTS candidate count = 0 in `64/65` cases:** FTS did not merely lose in RRF fusion — `websearch_to_tsquery('english', question)` returned zero matching chunks before fusion in 64 of 65 cases.
- **Only `1/65` case (`GQ-040`, `version-sensitive`) had pre-fusion FTS hits (`4` candidates, `3` in final top-5):**
  - Question: *"According to the active fraud-scoring-engine runbook, should on-call engineers run FLUSHDB ASYNC on redis-feature-store during a cache-miss **or** 504 incident?"*
  - Actual `tsquery`: `'accord' & 'activ' & ... & 'cache-miss' <-> 'cach' <-> 'miss' | '504' & 'incid'`
  - Because `&` binds tighter than `|` in PostgreSQL `tsquery`, the right disjunct `('504' & 'incid')` matched 4 unrelated chunks (`fraud-scoring-engine-model-504-2026-11-20`, `notification-dispatcher-ext-pm-2026-10-31`, `notification-dispatcher-dlq-2026-11-29`, plus 1 more). RRF ranked those 3 FTS-only hits into top-5 and evicted rank-5 vector expected document `fraud-scoring-engine-stampede-runbook` — accounting for the entire drop in M8 Document Recall@5 from Vector `65/79 (0.823)` to Hybrid `64/79 (0.810)`.
- **Why the remaining 64/65 cases returned 0 FTS candidates under strict `&`:**
  1. Conversational framing words absent from document prose (`exact`, `error`, `code`, `still`, `compliant`, `accord`, `current`) are required by `&`.
  2. `ChunkFullTextIndex` indexes `chunk.content` only ([full_text_build.py](../../../src/ingestion/full_text_build.py)); hyphenated `document_id` slugs or formatted dates in questions (e.g. `auth-gateway` vs `"Auth Gateway"`, `2026-10-14` vs `"October 14, 2026"`) fail `&`.
  3. Multi-hop questions combine terms across 2–3 documents into one `&` clause on single chunks.

### M8 Hybrid Failure Breakdown by Question Category

| Category | Total cases | Pre-fusion `FTS > 0` | Final `full_text != null` | Document misses | Section misses | ACL leaks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `exact identifier` | 10 | 0 | 0 | 3 (`GQ-023`, `026`, `048`) | 7 | 0 |
| `semantic symptom` | 10 | 0 | 0 | 3 (`GQ-031`, `032`, `053`) | 10 | 0 |
| `multi-hop` | 10 | 0 | 0 | 4 (`GQ-034`, `058`, `061`, `062`) | 10 | 0 |
| `version-sensitive` | 10 | 1 (`GQ-040`) | 1 (`GQ-040`) | 3 (`GQ-040`, `064`, `066`) | 8 | 0 |
| `ACL-sensitive` | 12 | 0 | 0 | 1 (`GQ-ACL-017`) | 1 | 0 |
| `unanswerable` | 13 | 0 | 0 | 0 | 0 | 0 |

## 3. Disjoint Dev and Holdout FTS Experiments (FTS-only in PostgreSQL)

Two disjoint 12-case splits on `gold-eval-org` (zero question overlap with M8 or each other; all expected sections verified against `chunks`):
- **Dev:** [m6_fts_dev_questions.jsonl](../m6_fts_dev_questions.jsonl) (`12` cases: `13` expected documents, `19` expected sections)
- **Holdout:** [m6_fts_holdout_questions.jsonl](../m6_fts_holdout_questions.jsonl) (`12` cases: `14` expected documents, `18` expected sections)

### Dev Results (tuning & ablation)

| Strategy | Doc Recall@5 | Section Recall@5 | Pre-fusion `FTS > 0` | ACL leaks | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| `S0_baseline_websearch` | `0.0769` (`1/13`) | `0.0526` (`1/19`) | `1/12` | 0 | Only `DEV-FTS-003` matched (contained literal `"or"`) |
| `S1_or_all_tsrank_cd` | `0.9231` (`12/13`) | `0.6316` (`12/19`) | `12/12` | 0 | Missed 1 doc in `DEV-FTS-008` (`multi-hop`) |
| `S2b_or_clean_tsrank_cd` | `0.9231` (`12/13`) | `0.6316` (`12/19`) | `12/12` | 0 | Boilerplate removal with `ts_rank_cd` unchanged |
| `S2_or_clean_tsrank` | `1.0000` (`13/13`) | `0.6316` (`12/19`) | `12/12` | 0 | Best on Dev (1 SQL query) |
| `S3_ident_first_fallback_or` | `1.0000` (`13/13`) | `0.6316` (`12/19`) | `12/12` | 0 | 2 SQL queries |
| `S4_plain_and_fallback_ident_or` | `1.0000` (`13/13`) | `0.6316` (`12/19`) | `12/12` | 0 | 2–3 SQL queries |

### Holdout Results (frozen evaluation)

| Strategy | Doc Recall@5 | Section Recall@5 | Pre-fusion `FTS > 0` | ACL leaks | Per-case regression vs `S0` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `S0_baseline_websearch` | `0.0000` (`0/14`) | `0.0000` (`0/18`) | `0/12` | 0 | Baseline |
| `S1_or_all_tsrank_cd` | **`0.9286` (`13/14`)** | **`0.7778` (`14/18`)** | `12/12` | 0 | **0 regressions** (missed only `HOLD-FTS-001`) |
| `S2b_or_clean_tsrank_cd` | **`0.9286` (`13/14`)** | **`0.7778` (`14/18`)** | `12/12` | 0 | **0 regressions** (missed only `HOLD-FTS-001`) |
| `S2_or_clean_tsrank` | `0.7143` (`10/14`) | `0.5556` (`10/18`) | `12/12` | 0 | Overfit Dev; lost 3 cases vs `ts_rank_cd` |
| `S3_ident_first_fallback_or` | `0.6429` (`9/14`) | `0.3889` (`7/18`) | `12/12` | 0 | Over-filtered on shared service prefixes |
| `S4_plain_and_fallback_ident_or` | `0.6429` (`9/14`) | `0.3889` (`7/18`) | `12/12` | 0 | Same as `S3` |

### Key Conclusions and Unverified Scope

1. Replacing strict `AND` with cleaned token `OR` **while keeping `ts_rank_cd(search_vector, query, 32)`** (`S1_or_all_tsrank_cd` / `S2b_or_clean_tsrank_cd`) generalized strongly from Dev (`0.9231`) to Holdout (`0.9286` Doc Recall@5, `0.7778` Section Recall@5, `0` ACL leaks, `0` regressions vs `S0`).
2. `S2_or_clean_tsrank` and identifier-first fallbacks (`S3`/`S4`) looked better on Dev (`1.0000`) but regressed on Holdout (`0.7143` / `0.6429`), demonstrating why tuning without a holdout split is unsafe.

## 4. End-to-End Holdout Evaluation: `vector` vs `hybrid` (`S1`)

Executed sequentially through `POST /api/v1/queries` (`evaluate_vector_baseline.py`, `evidence_only`, `top_k=5`, `nomic-embed-text:latest` 768 dims, `gold-eval-org` active config `gold-eval-nomic-embed-text-ft-graph-v1`, local Ollama `127.0.0.1:11434`):
- Vector raw run: [holdout_vector_m6_fts_2026-12-10.json](holdout_vector_m6_fts_2026-12-10.json)
- Hybrid (`S1`) raw run: [holdout_hybrid_s1_m6_fts_2026-12-10.json](holdout_hybrid_s1_m6_fts_2026-12-10.json)

| Metric (Holdout, 12 cases) | `vector` | `hybrid` (`S1`) | Delta |
| --- | ---: | ---: | ---: |
| Document Recall@5 | `0.7857` (`11/14`) | **`0.9286` (`13/14`)** | `+0.1429` |
| Section Recall@5 | `0.6667` (`12/18`) | **`0.7778` (`14/18`)** | `+0.1111` |
| Citation accuracy (doc proxy) | `0.4364` | `0.4000` | `-0.0364` |
| Retrieval abstention accuracy | `1.0` (`11/11`, `0` neg) | `1.0` (`11/11`, `0` neg) | `0` |
| ACL leakage cases | `0` | `0` | `0` |
| Cases with `full_text != null` in top-5 | `0/12` | **`12/12`** (`59/60` chunks) | `+12/12` |
| Mean / p95 latency (ms) | `1050.6 / 7160` (incl. `HOLD-FTS-001` cold-start) | `576.0 / 721` (`505–721`) | `+~60–190 ms` warm |

### Per-Case Changes (`vector` vs `hybrid` `S1`)

- **Improved (`+2` documents, `+3` sections):**
  - `HOLD-FTS-008` (`multi-hop`): Doc `1/2 -> 2/2`, Sec `0/2 -> 1/2` (FTS surfaced `warehouse-etl-sync-v1-9-0-2026-11-18` at rank 3 via `full_text=0.4444`).
  - `HOLD-FTS-009` (`version-sensitive`): Doc `0/1 -> 1/1`, Sec `0/1 -> 1/1` (FTS surfaced `order-api-504-triage-runbook` at rank 2 via `full_text=0.3750`).
  - `HOLD-FTS-003` (`exact identifier`): Doc `1/1 -> 1/1`, Sec `1/2 -> 2/2` (FTS surfaced `#Mitigation` chunk with `idx_merchant_tax_rules_region_cat_date` at rank 4 via `full_text=0.2308`).
- **Regression (`-1` section at fixed doc recall):**
  - `HOLD-FTS-001` (`exact identifier`): Doc stayed `1/1` (`notification-dispatcher-cb-thrash-2026-11-17`), Sec `2/2 -> 1/2` because two `auth-gateway` chunks matching `"Redis"`/`"key"` under `OR` (`full_text=0.2308`) entered ranks 4–5 and displaced the second section chunk.
- **Unchanged (`8` cases):** `HOLD-FTS-002`, `004`, `005`, `006`, `007`, `010`, `011`, `012` kept identical Doc/Section Recall@5 and `0` ACL leaks (`HOLD-FTS-012` forbidden `mart-gate-runner-timeout-pm-2026-11-13` did not appear in any surface).

### Unverified Scope

- **Unverified (`chưa xác minh`):** Concurrency tests (`5 skipped` when `OPSBRAIN_CONCURRENCY_DATABASE_URL` is unset; `opsbrain_concurrency_test` currently contains leftover rows) and `hybrid_graph` with `S1` remain unrun.

## 5. M6 `S1` Regression Gate (`m6_s1_regression_questions.jsonl` + `gold_questions_v2.jsonl`)

### 5.1 Untouched 10-Case Regression Set ([m6_s1_regression_questions.jsonl](../m6_s1_regression_questions.jsonl))

- Raw runs: [vector](reg_vector_m6_s1_2026-12-10.json) | [hybrid `S1`](reg_hybrid_m6_s1_2026-12-10.json)
- `vector` vs `hybrid (S1)`:
  - Document Recall@5: `0.9000` (`9/10`) vs `0.9000` (`9/10`), `0` regressions
  - Section Recall@5: `0.8462` (`11/13`) vs `0.8462` (`11/13`), `0` regressions
  - Citation accuracy: `0.3111` vs `0.2889`
  - ACL leakage: `0` on both (`REG-S1-009`, `REG-S1-010`)
  - FTS presence in top-5: `0/10` vs `10/10` (4–5 hits/case)
  - Latency mean / max (ms): `553.4 / 885` vs `671.3 / 837`

### 5.2 Full M8 Set (`gold_questions_v2.jsonl`, 65 cases)

- Raw runs: [vector](vector_m8_s1_check_2026-12-10.json) | [hybrid `S1`](hybrid_m8_s1_check_2026-12-10.json)

| Metric | `vector` | `hybrid` (`S1`) | Delta |
| --- | ---: | ---: | ---: |
| Document Recall@5 | `0.8228` (`65/79`) | `0.8228` (`65/79`) | `0.0000` (vs old M8 hybrid `0.810`) |
| Section Recall@5 | `0.3980` (`39/98`) | **`0.4490` (`44/98`)** | **`+0.0510`** |
| `exact identifier` DocR@5 / SecR@5 | `0.8421` / `0.5238` | **`0.9474` / `0.6667`** | `+0.1053` / `+0.1429` |
| `semantic symptom` DocR@5 / SecR@5 | `0.7000` / `0.3000` | **`0.8000` / `0.4000`** | `+0.1000` / `+0.1000` |
| `multi-hop` DocR@5 / SecR@5 | `0.8438` / `0.3636` | `0.7813` / `0.3636` | `-0.0625` / `0.0000` |
| `version-sensitive` DocR@5 / SecR@5 | `0.8462` / `0.3529` | `0.7692` / `0.4118` | `-0.0769` / `+0.0588` |
| `ACL-sensitive` DocR@5 / SecR@5 | `0.8000` / `0.5714` | `0.8000` / `0.4286` | `0.0000` / `-0.1429` |
| Citation accuracy (doc proxy) | `0.4837` | `0.4744` | `-0.0093` |
| ACL leakage cases | `0` | `0` | `0` |
| Cases with `full_text != null` in top-5 | `0/65` | `65/65` | `+65/65` |
| Mean / p95 latency (ms) | `626.7 / 748` | `684.8 / 879` | `+58.1 ms` mean |

- **Document improvements (`+6` cases):** `GQ-026`, `GQ-034`, `GQ-048`, `GQ-053`, `GQ-061`, `GQ-066`.
- **Document regressions (`-6` cases):** `GQ-036` (`3/3 -> 2/3`, sec `3/4 -> 0/4`), `GQ-041` (`1/1 -> 0/1`, sec `2/2 -> 0/2`), `GQ-059` (`4/4 -> 3/4`), `GQ-060` (`3/3 -> 2/3`, sec `1/3 -> 0/3`), `GQ-062` (`2/3 -> 1/3`), `GQ-065` (`2/2 -> 1/2`).
- **Section-only regression:** `GQ-ACL-012` (doc stayed `1/1`, sec `2/2 -> 1/2`).
- **Pytest verification on isolated clean DB `opsbrain_m8_suite_clean`:** `test_query_api.py` + `test_query_audit.py` + `test_query_security.py` (`21 passed in 9.17s`); full suite (`327 passed, 5 skipped in 67.56s`, concurrency skipped).

## 6. Gate Decision — 2026-12-10

- **Accepted (`S1` as M6 full-text source baseline):** Project owner accepted `S1` (`build_full_text_query` OR-tokenized `websearch_to_tsquery` + `ts_rank_cd(..., 32)`) as the baseline full-text source in [full_text_search.py](../../../src/retrieval/full_text_search.py) and [minimal-api.md](../../contracts/minimal-api.md) §12.2.1.
- **Limitation / not closed:** Overall `hybrid` retrieval quality is **not** accepted as passing yet. While `S1` restored FTS participation (`65/65` M8 cases), preserved `0` ACL leakage, improved Section Recall@5 (`0.3980 -> 0.4490`), and raised `exact identifier` Recall@5 (`0.8421 -> 0.9474`), unweighted 1:1 RRF leaves 6 M8 document regressions (`GQ-036`, `041`, `059`, `060`, `062`, `065`) and net Document Recall@5 tied with `vector` (`0.8228`). Concurrency tests (`5 skipped`) also remain to be verified against a clean `opsbrain_concurrency_test` database.
