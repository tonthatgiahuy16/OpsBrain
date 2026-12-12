# V2 instrumented 3× replay — 2026-12-12

## Scope

Nine of the ten frozen [v2 cases](../answer_mode_holdout_v2.jsonl) ran three times each through the live answer endpoint. `AH2-005` was excluded because it belongs to the retrieval branch. V2 is development/regression data after its failures were used to change the planner, so this is not an independent quality claim and not an ACL evaluation.

- Corpus: synthetic `gold-vault` loaded in the local `opsbrain_test` database; retrieval `hybrid`, `top_k=5`, `gold-eval-reader`.
- Runtime: Ollama `0.40.22`, `qwen3:4b` (`359d7dd4bcda…`), `nomic-embed-text:latest` (`0a109f422b47…`), one Windows host, one API process on `127.0.0.1:8010`.
- Planner: prompt/schema `v3` with the new anchor rule (a measurable part must name a numeric value; numeric anchors must be a whole token in the excerpt).
- Generator: prompt `v1`, schema `v2` (citation-id enum limited to the evidence selected by the plan).
- Workspace: uncommitted changes on `HEAD 8d29a51`. Source SHAs are listed under Provenance.

The evaluator used a dedicated local token for `gold-eval-reader`; the token and its map were kept in a temporary directory and are not in the repository.

## Method

Twenty-seven sequential `POST /api/v1/queries` calls, one token, the original v2 question text, `response_mode=answer`. Each attempt recorded its own `request_id`. The evaluator then joined `audit_events` read-only by `request_id` to attach `plan_reason`, `error_detail`, and verifier latency. Because all 27 calls returned HTTP 200, no `evidence_only` re-ask was needed.

Attribution labels mean: `model_unsupported` = the planner refused; `backend_anchor_unsupported` = the planner claimed support but the backend rejected the claimed value. The second label is a guard catch, not a model success.

## Results

| Case | Run 1 | Run 2 | Run 3 | Reading |
| --- | --- | --- | --- | --- |
| AH2-001 | answered | answered | answered | Both configuration keys and the fallback prefix, cited `cit_2`, 3/3 |
| AH2-002 | answered | answered | answered | 13 gates and the retained 1500-second timeout, 3/3 |
| AH2-003 | abstained, model | abstained, model | abstained, model | Stable false negative; see below |
| AH2-004 | answered | answered | answered | `notif.outbound.v1` and `notif.outbound.dlq.v1`, 3/3 under generator prompt v1 |
| AH2-006 | abstained, model | abstained, model | abstained, model | Staging-only source; correct 3/3 |
| AH2-007 | abstained, **backend anchor** | abstained, model | abstained, model | Correct outcome 3/3, unstable cause |
| AH2-008 | abstained, model | abstained, model | abstained, model | Correct 3/3 |
| AH2-009 | abstained, model | abstained, model | abstained, model | Correct 3/3 |
| AH2-010 | abstained, model | abstained, model | abstained, model | Correct 3/3 |

All nine answered attempts cited the expected document, with no unknown citation id, no forbidden document, and no HTTP 5xx.

| Metric | Value |
| --- | ---: |
| Cases with the expected outcome | 8/9 |
| Unanswerable attempts abstained | 15/15 |
| Model-attributed abstentions | 17/18 |
| Guard-attributed abstentions | 1/18 |
| Answerable attempts answered | 9/12 |
| Answered attempts citing the expected source | 9/9 |
| Citation-hallucination attempts | 0 |
| ACL-leak attempts | 0 |
| HTTP error attempts | 0 |
| Verifier p50 / p95 / max | 26.6 s / 57.9 s / 79.0 s |
| Total p50 / p95 / max | 40.1 s / 71.3 s / 98.3 s |

Stability: eight cases produced the same attributed outcome in all three runs. `AH2-007` produced the same final status but two different causes, so its attributed outcome is unstable.

## AH2-003 is a planner false negative, not a retrieval miss

A separate read-only `evidence_only` request with the same question (`a009f33d-9243-40a1-b837-f5ab088e5ef1`) returned five excerpts, two from `inventory-worker`. One excerpt (`cit_2`, title "Inventory Worker Service") contains both requested facts in the same chunk:

- the batch `UPDATE` against `sku_stock_allocations` and `reservation_ledger`;
- the internal cleanup loop every 60 seconds for stale `PENDING` reservations.

The planner still classified at least one part as `missing` in all three answer-mode runs. The evidence includes the exact wording the model claims is absent, so this failure is in the planner contract/model decision, not in candidate retrieval. The earlier report's uncertainty about whether the facts co-occurred in one retrieved excerpt is now resolved for this corpus snapshot.

## AH2-007 still shows model inconsistency

One of three attempts claimed support for a part whose value the excerpt does not state; the anchor rule turned that into a controlled abstention. The other two attempts refused on their own. The final outcome was correct each time, but the model was not: a stable pass at this level can hide a different cause per run. This is why the evaluator now records `plan_reason` and treats differing causes as an unstable outcome.

The anchor rule added in this change is what converted the run-1 claim into abstention. Without a repeated replay, that single guard catch would have looked like a model refusal, which is how the earlier table overstated model performance.

## Limits

- Three repetitions per case are a stability probe, not a confidence interval; one host, one model digest, one token, one retrieval configuration.
- No holdout v3 exists yet. This run reuses a development set whose failures shaped the current code.
- No restricted-ACL case ran; the ACL columns of the evaluator only confirm that this set disclosed nothing forbidden.
- Generation latency is measured only for the nine answered attempts.
- The evaluator reports per-attempt metrics, so counts are 3× the case counts; per-case outcomes are in the table and in the raw run.

## Provenance

- Raw run: [ANSWER_MODE_V2_INSTRUMENTED_3X_2026-12-12.json](ANSWER_MODE_V2_INSTRUMENTED_3X_2026-12-12.json), 44,902 bytes, SHA-256 `5df647a0c614ed8bc677f46d4f44c17cf5c567388ea2944de94921ca5f908ce3`. Its absolute dataset path was normalized to a basename; all outcomes, timings, answers, and hashes are unchanged.
- Input was the frozen v2 file (SHA-256 `37289fcc0f1e487eef91499e1fcde9892788f66e460050e1f33d8d46bfeed01a`) minus `AH2-005`. The derived 9-case file had SHA-256 `2e1cabc67c5010993b0e880262de5ca0846ed84f7c56141655363b7e793317f5`; it is reproducible from the frozen file and was not committed.
- `answer_plan.py` `c40a905ea28d7b31f6a9dd379f7701d8833c2903053f5762b6fd29dbab688ba8`
- `generation.py` `17268773f4c300d2cf9cb8e34d998aec19e0c69f386f5a9f833994695ffcd688`
- `queries.py` `b977d8631fe64e2245eb0f91702faca604fb24e7ec9b6f6a0ff4164bda902014`
- `evaluate_answer_mode.py` `34f7b2484741561533205aa85ec9e96159d5c806fd06f1a971fdc3d1d04241bf`
