# Evaluation datasets and reports

These question sets use synthetic data. Each report records the corpus, configuration, raw runs, and scope of its results. Compare metrics across versions only after checking the corpus and retrieval strategies used in each report.

| Dataset | Purpose | Report |
| --- | --- | --- |
| [`gold_questions_v1.jsonl`](gold_questions_v1.jsonl) | M4 vector baseline on the 12-note `sample-vault`; 12 questions. | [Vector v1](runs/VECTOR_BASELINE_2026-11-18.md) |
| [`gold_questions_v1_1.jsonl`](gold_questions_v1_1.jsonl) | Adds section scoring and insufficient-evidence cases for vector retrieval; 5 questions. | [Vector v1.1](runs/VECTOR_BASELINE_GOLD_V1_1_2026-11-25.md) |
| [`gold_questions_v1_2.jsonl`](gold_questions_v1_2.jsonl) | Compares vector retrieval with hybrid FTS + RRF on the baseline corpus; 7 questions. | [Hybrid v1.2](runs/HYBRID_BASELINE_GOLD_V1_2_2026-11-27.md) |
| [`gold_questions_v1_3.jsonl`](gold_questions_v1_3.jsonl) | Adds multi-hop cases to compare vector, hybrid, and hybrid + graph; 9 questions. | [Graph v1.3](runs/GRAPH_M7_GOLD_V1_3_2026-12-09.md) |
| [`acl_sensitive_gold_questions_v0.jsonl`](acl_sensitive_gold_questions_v0.jsonl) | Separate ACL set on `acl-eval-org` with restricted fixtures; 5 questions. It uses a different corpus from the v1 series. | [ACL v0](runs/ACL_BASELINE_2026-11-26.md) |
| [`gold_questions_v2.jsonl`](gold_questions_v2.jsonl) | M8 expansion to 107 notes (`sample-vault` + `gold-vault`) and 65 questions covering ACL, document lifecycle, and retrieval. | [Current M8 v2 rerun](runs/M8_GOLD_V2_REPORT_2026-12-10_RERUN.md) and [manifest](runs/M8_GOLD_V2_BASELINE_2026-12-10_RERUN.json) |
| [`answer_sufficiency_holdout_v1.jsonl`](answer_sufficiency_holdout_v1.jsonl) | New 10-case offline sufficiency holdout, created after freezing gate v3; labels reviewed and approved by Huy. | [Sufficiency gate report](runs/ANSWER_SUFFICIENCY_GATE_2026-12-11.md) |
| [`gold_questions_v2.jsonl`](gold_questions_v2.jsonl) + [`answer_sufficiency_holdout_v1.jsonl`](answer_sufficiency_holdout_v1.jsonl) | Answer endpoint E2E through a live server: M8 for latency/leak/citation integrity, holdout for answer quality. | [Answer-mode E2E report](runs/ANSWER_MODE_E2E_2026-12-11.md) |

Raw runs are in [`runs/`](runs/). The current M8 rerun uses fresh API responses and the present labels. Earlier pre-fix and offline-rescored captures were archived outside the repository.

For the answer endpoint, `scripts/evaluate_answer_mode.py` runs `response_mode: answer` through a live server and records HTTP failures, citation hallucinations, ACL leaks, and per-stage latency. Pass `--split m8` for the development set (latency, leak, and citation-integrity checks only) and `--split holdout` for an independent quality set; do not present an M8 answer run as independent evidence that the answer path is correct.
