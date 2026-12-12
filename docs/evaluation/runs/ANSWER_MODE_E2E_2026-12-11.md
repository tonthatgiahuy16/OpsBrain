# Answer-mode E2E evaluation — 2026-12-11

## Scope

This run exercises `POST /api/v1/queries` with `response_mode: answer` through a live local API. It records what a client receives, not just what the verifier decides offline: HTTP failures, `502 generation_invalid`, citation membership, ACL disclosure, answer presence, and per-stage latency.

- API: `uvicorn src.main:app` on `127.0.0.1:8010`, database `opsbrain_test`, corpus `gold-eval-org` (107 documents).
- Retrieval: `strategy: hybrid`, `top_k: 5`.
- Models: `qwen3:4b` for verifier and generator, `nomic-embed-text` for retrieval; CPU-only host.
- Datasets: [`gold_questions_v2.jsonl`](../gold_questions_v2.jsonl) as M8 **development** data, and [`answer_sufficiency_holdout_v1.jsonl`](../answer_sufficiency_holdout_v1.jsonl) as the independent holdout.
- Raw runs: [`ANSWER_MODE_M8_E2E_2026-12-11.json`](ANSWER_MODE_M8_E2E_2026-12-11.json), [`ANSWER_MODE_HOLDOUT_E2E_2026-12-11.json`](ANSWER_MODE_HOLDOUT_E2E_2026-12-11.json).

M8 was used to tune the sufficiency gate, so its answer metrics below are **not** independent quality evidence. M8 is used here only for end-to-end health, latency, ACL-leak detection, and citation-hallucination checks. Answer quality is judged on the holdout.

## M8 development run (65 cases)

| Metric | Value |
|---|---|
| Answered (`200 answered`) | 22 |
| Abstained (`200 abstained`) | 38 |
| `502 generation_invalid` | 5 |
| Citation hallucinations | 0 |
| ACL leaks | 0 |
| Answerable cases answered | 21 / 43 (48.8%) |
| Unanswerable cases abstained | 21 / 22 |
| Abstention accuracy (60 scored cases) | 42 / 60 (70.0%) |
| Answered cases citing an expected document | 20 / 21 (95.2%) |

Latency per stage (warm model, milliseconds):

| Stage | Count | Avg | p50 | p95 | Max |
|---|---:|---:|---:|---:|---:|
| Retrieval | 60 | 1,097 | 941 | 1,765 | 6,432 |
| Verifier | 60 | 14,593 | 0 | 37,392 | 40,873 |
| Generation | 22 | 51,207 | 50,971 | 63,268 | 71,435 |
| Total | 60 | 34,466 | 1,506 | 98,105 | 114,224 |

The verifier median is `0` because most cases are rejected or accepted by the deterministic gate without an LLM call. The first cases after a cold model load were slower; the table reflects the steady-state warm run.

## Holdout run (10 cases)

`data-lead-01` was granted `query:execute` through the `gold-eval-query` role in the evaluation corpus before this run, so the ACL-positive case `ASH-005` is scored here.

| Metric | Value |
|---|---|
| Scored cases | 10 |
| Answered | 6 |
| Abstained | 4 |
| HTTP errors | 0 |
| Citation hallucinations | 0 |
| ACL leaks | 0 |
| Answerable cases answered | 5 / 5 |
| Unanswerable cases abstained | 4 / 5 |
| Abstention accuracy | 9 / 10 (90.0%) |
| Answered cases citing the source document | 5 / 6 (83.3%) |

Latency per stage (warm model, milliseconds):

| Stage | Count | Avg | p50 | p95 | Max |
|---|---:|---:|---:|---:|---:|
| Retrieval | 10 | 946 | 913 | 1,349 | 1,349 |
| Verifier | 10 | 1,656 | 2,477 | 3,205 | 3,205 |
| Generation | 6 | 16,217 | 9,730 | 36,817 | 36,817 |
| Total | 10 | 12,333 | 12,197 | 41,000 | 41,000 |

### Qualitative review

| Case | Expected | Observed | Result |
|---|---|---|---|
| ASH-001 | Mitigation and verification time for inventory cleanup lag | Correct mitigation steps and `03:55+07:00` verification, citations matched source | Pass |
| ASH-002 | DLQ cause and replay command | Correct cause and `dlq-replayer` rate, cited source | Pass |
| ASH-003 | Why fraud scoring served stale rules and what restored them | Answered a different incident (`redis-stampede` rollback) and cited that unrelated document | **Fail — wrong document** |
| ASH-004 | Query and feature flag for order-api 504 | Stated the DB-pool cause; omitted both the query and `ENABLE_SYNC_TAX_BREAKDOWN` | **Partial** |
| ASH-005 | ACL-positive restricted postmortem | Answered with the native-allocator ceiling from the restricted postmortem, cited the expected document | Pass |
| ASH-006 | Unanswerable (restricted interval/schema) | `200 abstained` | Pass |
| ASH-007 | Unanswerable (Slack channel ID) | `200 abstained` | Pass |
| ASH-008 | Partially supported multi-part | `200 abstained` | Pass |
| ASH-009 | Version-negative | `200 abstained` | Pass |
| ASH-010 | Count supported, CI job missing | Answered only the count | **Fail — false positive** |

The two main quality failures are not citation hallucinations: every returned citation existed in `evidence[]`. They are **evidence-choice and sufficiency errors** — the verifier accepted related but non-answering evidence (ASH-003), or accepted a partial answer to a multi-part question (ASH-010, ASH-004).

## Generation validation failures

Five M8 cases were rejected by strict citation validation with `502 generation_invalid`: `GQ-026`, `GQ-029`, `GQ-037`, `GQ-061`, `GQ-062`. The endpoint returned no answer and recorded no evidence in the failure audit.

The recorded failure codes for generation-invalid responses in this run were `sentence_1_identifier_not_supported_by_citation`, `sentence_2_identifier_not_supported_by_citation` or `sentence_3_identifier_not_supported_by_citation`. No failure was a citation-membership error (`citation_id_unknown`, `citation_id_malformed`, `citations_missing`), so the rejection is identifier grounding: the model placed a technical identifier in a sentence whose cited excerpt (and the question) did not contain it. Generation is non-deterministic at temperature `0` on this CPU/model combination, so the exact failing set changes between reruns; after identifier matching was tightened to exact tokens, `GQ-026`, `GQ-037`, `GQ-061` and `GQ-062` were rejected in both runs while `GQ-029` failed only in this run.

## Interpretation

- The answer path now fails closed: no HTTP `200` answer is returned unless all citations exist in `evidence[]` and explicit identifiers are supported by the cited excerpt or the question.
- Exact-token identifier matching increases `502 generation_invalid` slightly (5 of 65 M8 cases) because a paraphrased identifier no longer passes as a substring of a longer one. The trade-off is deliberate: a rejected answer is safer than an unsupported identifier.
- In this run, no citation hallucination and no ACL leak were observed in either dataset, including the ACL-positive holdout case `ASH-005`.
- Sufficiency is the weak link: it can pass related-but-wrong evidence and accept partial answers to multi-part questions. The next iteration should target evidence-choice and multi-part coverage, not citation formatting.
- CPU latency is acceptable for development but not interactive use: steady-state generation is roughly 10–70 seconds, with cold starts above 100 seconds.

The holdout's `9/10` abstention accuracy measures only whether the API chose `answered` or `abstained`. Among the five answerable cases, qualitative review found three complete answers (`ASH-001`, `ASH-002`, `ASH-005`), one answer citing the wrong incident (`ASH-003`), and one incomplete answer (`ASH-004`). The `ASH-010` response answered only the supported part of an unanswerable question.

The automated ACL-leak check compares returned evidence document IDs with the dataset's listed forbidden IDs; it is not a complete ACL proof. Citation validation checks membership and selected identifier tokens, not factual entailment. Calendar years are deliberately excluded from identifier matching, so that check alone can accept an incorrect year. The latency tables use HTTP `200` responses with stage timings; the five M8 `502` cases have no stage timings in the raw run and are excluded from those percentiles.

## Reproduction

```powershell
# API (separate shell, test database and local Ollama)
.\.venv\Scripts\python.exe -m uvicorn src.main:app --host 127.0.0.1 --port 8010

# M8 development run
.\.venv\Scripts\python.exe scripts/evaluate_answer_mode.py `
  --dataset docs/evaluation/gold_questions_v2.jsonl `
  --split m8 --base-url http://127.0.0.1:8010 `
  --tokens-json "$env:TEMP\opsbrain-gold-eval\tokens.json" `
  --token gold-eval-default-reader --strategy hybrid `
  --output "$env:TEMP\opsbrain-gold-eval\answer_mode_m8_e2e.json"

# Holdout run
.\.venv\Scripts\python.exe scripts/evaluate_answer_mode.py `
  --dataset docs/evaluation/answer_sufficiency_holdout_v1.jsonl `
  --split holdout --dataset-version answer-sufficiency-holdout-v1 `
  --base-url http://127.0.0.1:8010 `
  --tokens-json "$env:TEMP\opsbrain-gold-eval\tokens_ext.json" `
  --token gold-eval-default-reader --strategy hybrid `
  --output "$env:TEMP\opsbrain-gold-eval\answer_mode_holdout_e2e.json"
```

`tokens_ext.json` adds a token for `data-lead-01`, which holds `query:execute` through the `gold-eval-query` role in the evaluation corpus. Without that grant, `ASH-005` returns `403` and cannot be scored.
