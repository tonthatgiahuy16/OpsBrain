# M6 Fusion Quality Experiment (Weighted RRF `F3`) — 2026-12-10

## 1. Scope and Implementation

- **Full-text source baseline preserved (`S1`):** OR-tokenized `build_full_text_query` with `ts_rank_cd(..., 32)` in [full_text_search.py](../../../src/retrieval/full_text_search.py).
- **Selected fusion change (`F3_rrf_025`):** Weighted Reciprocal Rank Fusion in [hybrid.py](../../../src/retrieval/hybrid.py) (`VECTOR_RRF_WEIGHT = 1.0`, `FTS_RRF_WEIGHT = 0.25`, `k = 60`), documented in [minimal-api.md](../../contracts/minimal-api.md) §12.2.1 and tested in [test_hybrid_retrieval.py](../../../tests/test_hybrid_retrieval.py).
- **M8 baseline unchanged:** [gold_questions_v2.jsonl](../gold_questions_v2.jsonl) and raw M8 baseline runs remain untouched.

## 2. Why Unweighted 1:1 RRF Regressed on M8 under `S1`

With `S1` (`OR` tokens + `ts_rank_cd(..., 32)`), generic words (`runbook`, `active`, `Redis`, `key`) gave unrelated chunks top FTS ranks and scores (`0.2308–0.4737`), e.g. on `GQ-036` and `GQ-041`. Under unweighted `1:1` RRF (`1/(60+rank)` each), high-rank FTS-only chunks displaced strong semantic vector hits (`0.783–0.827`) out of `top_k = 5`. Setting `vector_weight = 1.0` and `full_text_weight = 0.25` keeps semantic ranking primary while allowing consistent lexical matches (`FTS` boosts and exact-identifier / symptom hits) to surface without letting single-source FTS noise evict rank-1–2 vector hits.

## 3. Ablation on Dev (`12` cases) and `M8_12_DIAG` (`12` M8 diagnostic cases)

`M8_12_DIAG` contains the `6` M8 cases that regressed under `S1` 1:1 RRF (`GQ-036, 041, 059, 060, 062, 065`) plus the `6` cases that gained (`GQ-026, 034, 048, 053, 061, 066`), tuned together with [m6_fts_dev_questions.jsonl](../m6_fts_dev_questions.jsonl):

| Variant | Weights / Filter | Dev DocR@5 (`13`) | Dev SecR@5 (`19`) | `M8_12_DIAG` DocR@5 (`28`) | `M8_12_DIAG` SecR@5 (`33`) | `GQ-036` | `GQ-041` | ACL leaks |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Vector` | `w_vec=1.0, w_fts=0.0` | `1.0000` (`13/13`) | `0.7895` (`15/19`) | `0.7143` (`20/28`) | `0.3333` (`11/33`) | `3/3 (3)` | `1/1 (2)` | 0 |
| `F0_rrf_1_1` | `1.0 / 1.0` | `1.0000` (`13/13`) | `0.6842` (`13/19`) | `0.7143` (`20/28`) | `0.2727` (`9/33`) | `2/3 (0)` | `0/1 (0)` | 0 |
| `F1_rrf_050` | `1.0 / 0.50` | `1.0000` (`13/13`) | `0.6842` (`13/19`) | `0.7857` (`22/28`) | `0.3030` (`10/33`) | — | `0/1 (0)` | 0 |
| `F2_rrf_035` | `1.0 / 0.35` | `1.0000` (`13/13`) | `0.6842` (`13/19`) | `0.7857` (`22/28`) | `0.2727` (`9/33`) | — | `0/1 (0)` | 0 |
| **`F3_rrf_025`** | **`1.0 / 0.25`** | `1.0000` (`13/13`) | `0.6842` (`13/19`) | **`0.8571` (`24/28`)** | `0.3333` (`11/33`) | **`3/3 (1)`** | **`1/1 (1)`** | **0** |
| `F4_min2_rrf_050` | `>=2` tokens + `0.50` | `1.0000` (`13/13`) | `0.6842` (`13/19`) | `0.8214` (`23/28`) | `0.3636` (`12/33`) | — | — | 0 |
| `F5_min2_rrf_035` | `>=2` tokens + `0.35` | `1.0000` (`13/13`) | `0.6842` (`13/19`) | `0.8214` (`23/28`) | `0.3333` (`11/33`) | — | — | 0 |

## 4. Untouched Evaluation Set (`m6_fusion_eval_questions.jsonl`, `12` cases)

Run via `scripts/evaluate_vector_baseline.py` against live PostgreSQL (`opsbrain_test` / `gold-eval-org`) + local Ollama `nomic-embed-text` (`top_k = 5`, `response_mode = evidence_only`, `--dataset-version m6-fusion-eval-2026-12-10`):

- Raw runs: [fusion_eval_vector_2026-12-10.json](fusion_eval_vector_2026-12-10.json), [fusion_eval_hybrid_rrf025_2026-12-10.json](fusion_eval_hybrid_rrf025_2026-12-10.json).

| Strategy | Doc Recall@5 | Section Recall@5 | AnyHit (`11` ans.) | CitDoc (proxy) | Retr. Abstention | ACL leaks | Latency mean / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector` | `0.8462` (`11/13`) | `0.7368` (`14/19`) | `0.9091` (`10/11`) | `0.4000` | `1.0000` (`11` total, `0` neg) | 0 | `485.92ms` / `529.0ms` |
| `hybrid` (`F3`) | **`0.9231` (`12/13`)** | `0.7368` (`14/19`) | **`1.0000` (`11/11`)** | `0.3636` | `1.0000` (`11` total, `0` neg) | **0** | `572.5ms` / `686.0ms` |

Per-category (`fusion_eval`):
- `ACL-sensitive` (`n=2`): DocR@5 `1.0 -> 1.0`, SecR@5 `1.0 -> 1.0`, latency `515.0ms -> 580.0ms` (note `FUS-EVAL-012` has `answerable=false` with authorized hits returning `abstained=false` under `evidence_only`, so `Answerability Abstention = 0.9167` across all 12 cases).
- `exact identifier` (`n=3`): DocR@5 `1.0 -> 1.0`, SecR@5 `1.0 -> 1.0`, latency `482.0ms -> 596.33ms`.
- `multi-hop` (`n=3`): DocR@5 `0.6000 -> 0.8000` (`FUS-EVAL-007` gained `0/2 -> 1/2` docs), SecR@5 `0.3333 -> 0.3333`, latency `477.33ms -> 578.33ms`.
- `semantic symptom` (`n=2`): DocR@5 `1.0 -> 1.0`, SecR@5 `0.6667 -> 0.6667`, latency `463.0ms -> 550.5ms`.
- `version-sensitive` (`n=2`): DocR@5 `1.0 -> 1.0`, SecR@5 `1.0 -> 1.0`, latency `498.5ms -> 542.5ms`.
- **Per-case regressions on `fusion_eval`:** `0` across all `12` cases.

## 5. Full M8 Verification (`gold_questions_v2.jsonl`, `65` cases)

Raw runs: [vector_m8_fusion_check_2026-12-10.json](vector_m8_fusion_check_2026-12-10.json), [hybrid_m8_rrf025_check_2026-12-10.json](hybrid_m8_rrf025_check_2026-12-10.json), compared against [hybrid_m8_gold_v2_2026-12-10_rerun.json](hybrid_m8_gold_v2_2026-12-10_rerun.json) and [hybrid_m8_s1_check_2026-12-10.json](hybrid_m8_s1_check_2026-12-10.json).

| Run | Doc Recall@5 (`79`) | Section Recall@5 (`98`) | AnyHit | CitDoc (proxy) | Retr. Abstention | ACL leaks | Latency mean / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `vector` (2026-12-10 check) | `0.8228` (`65/79`) | `0.3980` (`39/98`) | `0.9070` | `0.4837` | `1.0000` (`43` total, `0` neg) | 0 | `511.02ms` / `650.0ms` |
| `hybrid` M8 baseline (`S0`) | `0.8101` (`64/79`) | `0.3980` (`39/98`) | `0.8837` | `0.4791` | `n/a` | 0 | `633.69ms` / `747.0ms` |
| `hybrid` `S1 + RRF 1:1` (`F0`) | `0.8228` (`65/79`) | `0.4490` (`44/98`) | `0.9302` | `0.4744` | `1.0000` (`43` total, `0` neg) | 0 | `684.83ms` / `879.0ms` |
| **`hybrid` `S1 + F3 (1.0 / 0.25)`** | **`0.8734` (`69/79`)** | **`0.4490` (`44/98`)** | **`0.9535`** | **`0.4930`** | `1.0000` (`43` total, `0` neg) | **0** | `604.0ms` / `747.0ms` |

### M8 Per-Category Comparison (`DocR@5` / `SecR@5`)

| Category (`n`) | `vector` | `hybrid` (`S0` M8) | `hybrid` (`S1 + RRF 1:1`) | `hybrid` (`S1 + F3 0.25`) |
| --- | --- | --- | --- | --- |
| `ACL-sensitive` (`12`) | `0.8000` / `0.5714` | `0.8000` / `0.5714` | `0.8000` / `0.4286` | **`0.8000` / `0.5714`** |
| `exact identifier` (`10`) | `0.8421` / `0.5238` | `0.8421` / `0.5238` | `0.9474` / `0.6667` | **`0.9474` / `0.6667`** |
| `multi-hop` (`10`) | `0.8438` / `0.3636` | `0.8438` / `0.3636` | `0.7813` / `0.3636` | **`0.8750`** / `0.3333` |
| `semantic symptom` (`10`) | `0.7000` / `0.3000` | `0.7000` / `0.3000` | `0.8000` / `0.4000` | **`0.8000` / `0.4000`** |
| `version-sensitive` (`10`) | `0.8462` / `0.3529` | `0.7692` / `0.3529` | `0.7692` / `0.4118` | **`0.8462` / `0.4118`** |
| `unanswerable` (`13`) | `n/a` (answ abst `0.0`) | `n/a` (answ abst `0.0`) | `n/a` (answ abst `0.0`) | `n/a` (answ abst `0.0`) |

### Key M8 Per-Case Deltas (`Vector` -> `S1 RRF 1:1` -> `S1 F3 0.25`)

- **Recovered `S1 RRF 1:1` regressions:**
  - `GQ-036` (`multi-hop`): `3/3 (3/4 sec)` -> `2/3 (0/4)` -> **`3/3 (1/4 sec)`** (still `-2` expected sections vs Vector).
  - `GQ-041` (`version-sensitive`): `1/1 (2/2 sec)` -> `0/1 (0/2)` -> **`1/1 (1/2 sec)`** (all expected docs recovered; `-1` section vs Vector).
  - `GQ-059` (`multi-hop`): `4/4 (2/4)` -> `3/4 (2/4)` -> **`4/4 (2/4)`**.
  - `GQ-060` (`multi-hop`): `3/3 (1/3)` -> `2/3 (0/3)` -> **`3/3 (1/3)`**.
  - `GQ-062` (`multi-hop`): `2/3 (1/3)` -> `1/3 (1/3)` -> **`2/3 (1/3)`**.
  - `GQ-ACL-012` (`ACL-sensitive`): `1/1 (2/2)` -> `1/1 (1/2)` -> **`1/1 (2/2)`**.
- **Preserved `S1` gains over `Vector`:** `GQ-026` (`1/2 -> 2/2`), `GQ-034` (`1/3 -> 2/3`), `GQ-048` (`1/2 -> 2/2`), `GQ-053` (`0/1 -> 1/1`), `GQ-066` (`0/1 -> 1/1`), plus section gains on `GQ-040`, `GQ-049`, `GQ-052`, `GQ-054`, `GQ-063`.
- **Remaining tradeoffs vs `Vector` / `S1 RRF 1:1`:**
  - `GQ-065` (`version-sensitive`): `vec 2/2 (0/2)` -> `rrf025 1/2 (0/2)` (`-1` doc vs Vector, does not lose all evidence).
  - `GQ-061` (`multi-hop`): `vec 2/3 (0/3)` -> `s1_rrf1 3/3 (2/3)` -> `rrf025 2/3 (1/3)`.
  - Section deltas `(-1` vs `S1 RRF 1:1)` on `GQ-035`, `GQ-037`, `GQ-067` (total `SecR@5` stays `0.4490`, `44/98`, matching `S1 RRF 1:1` and `+5` sections above Vector `39/98`).

## 6. Verification and Known Boundaries

- **Static checks:** `git diff --check` passed; `python -m compileall -q src scripts tests` passed.
- **Focused ACL/FTS/Hybrid/Query tests (`opsbrain_m8_suite_clean`):** `44 passed in 13.12s` covering `tests/test_hybrid_retrieval.py`, `tests/test_full_text_search.py`, `tests/test_evaluate_vector_baseline.py`, `tests/test_query_api.py`, `tests/test_query_audit.py`, `tests/test_query_security.py`, `tests/test_acl_database_enforcement.py`.
- **Full pytest suite (`opsbrain_m8_suite_clean`):** `328 passed, 5 skipped in 55.24s` (the `5` skipped tests are concurrency tests skipped because `OPSBRAIN_CONCURRENCY_DATABASE_URL` was unset — **chưa xác minh** in this run).
- **Remaining retrieval limits outside M6 fusion scope:** Graph expansion (`M7`) and chunk-selection quality (`GQ-036`/`GQ-041` section recall, `GQ-065` second doc) remain open for subsequent M7/chunk experiments, and the `13` M8 `unanswerable` cases still await a response/sufficiency gate.
