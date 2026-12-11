# Answer sufficiency gate — development baseline, 2026-12-11

## Scope and configuration

This is an offline verifier evaluation over previously captured `response_mode=evidence_only` API responses. It is not a fresh query API run, an answer-generation run, or an independent holdout result. The M8 negative cases were inspected while choosing the gate's lexical threshold, so the M8 result is a development baseline.

- Source: `hybrid_graph_threshold_m8_2026-12-11.json`, SHA-256 `b565bc5a7b8389888dfe40de5976caf1865beebca8b7853ad2b32edef39461dd`; `gold_questions_v2.jsonl`, SHA-256 `d8088d38091857ff676af7f88d2bd7379afadfe23c77d495be71679338cbc031`.
- Source run: synthetic `gold-eval-org` corpus, `top_k=5`, `nomic-embed-text` 768 dimensions; see [M7 graph threshold report](M7_GRAPH_THRESHOLD_2026-12-11.md) for its API capture settings. The verifier used the same saved evidence, without a new retrieval call.
- Verifier: local Ollama `qwen3:4b`, installed model ID `359d7dd4bcda`, CPU, prompt `v2`, gate `v2`, temperature `0`, `think=false`, `num_predict=64`, 120-second request timeout. Only authorized response `citation_id`, `title`, and 500-character `excerpt` were sent with the question. No generator synthesis was called.
- The raw per-case verifier decisions were produced by `python -m scripts.evaluate_answer_sufficiency --raw-run docs/evaluation/runs/hybrid_graph_threshold_m8_2026-12-11.json --gold docs/evaluation/gold_questions_v2.jsonl --output <local-ignored-path>`. The decision file is local and excluded from Git.

## Results

| Gold answerability | Gate allows answer path | Gate abstains |
| --- | ---: | ---: |
| Answerable (43) | 26 | 17 |
| Unanswerable (22) | 0 | 22 |

All 65 cases returned a decision; none reported verifier unavailability. Among 43 answerable cases, 16 were rejected by the lexical/identifier prefilter and one (`GQ-030`) by the Ollama verifier. Among 22 unanswerable cases, 19 were rejected by the prefilter and three (`GQ-043`, `GQ-046`, `GQ-072`) by Ollama. The 17 false negatives show a substantial answerability-recall cost. Zero false positives on this tuned synthetic set does not establish generalization or semantic safety.

Earlier development runs with prompt `v1` on DEV 16 cases yielded 1/15 answerable pass and 1/1 unanswerable abstain. Prompt `v2` before the final lexical guard improved DEV to 12/15 answerable pass but incorrectly allowed its one unanswerable case. A second V2 16-case set similarly had 13/15 answerable pass and incorrectly allowed its one unanswerable case. These failures motivated the exact-identifier and question-term guards; they are not independent post-change validation.

## Remaining verification

- Obtain a separately reviewed answerability set with enough negative, ACL-sensitive, multi-part and version-sensitive questions, never used to set the threshold or prompt. Record reviewer identity and case-level rationale.
- Run the final gate through the authenticated `answer` API with ACL-negative tests and compare its decisions with offline evaluation. In this slice, API tests use controlled verifier responses; no full 65-case API answer-mode run was performed.
- Measure verifier latency separately from retrieval, especially on CPU. The offline run took multiple minutes for 65 cases; no production latency target is defined.
- Answer synthesis, citation validation for generated text, and end-to-end Obsidian integration remain unimplemented.

## Follow-up: loosened prefilter and new holdout

After the development runs above, gate `v3` stopped treating ordinary `-` phrases as exact identifiers. Dot and underscore identifiers remain exact requirements; hyphenated terms still count toward the 50% coverage floor. The frozen `src/retrieval/sufficiency.py` Git blob hash before holdout creation and evaluation was `3727991f1eaee763866fc6f369ebf1f7b3f99a37`. No gate or prompt change was made after reading the new holdout verdicts.

The new [holdout v1](../answer_sufficiency_holdout_v1.jsonl) has 10 synthetic cases (5 answerable, 5 unanswerable), including a hyphen paraphrase, multi-part questions, a restricted positive context, and a restricted negative context. Its SHA-256 is `513e2103708828269bd2ce9e03914ba16f3927551cf3366004113ff1557f8639`. The evidence excerpts were assembled from the cited synthetic notes before running the verifier; this is an **offline sufficiency holdout**, not a fresh API retrieval run. All 10 labels were reviewed and approved by Huy (`approved_by_huy`).

Run command (default `OLLAMA_LLM_MODEL` in `src/config.py`, `.env.example`, and `docker-compose.yml` is now aligned to `qwen3:4b`, with `OLLAMA_BASE_URL=http://127.0.0.1:11434`):

```text
python -m scripts.evaluate_answer_sufficiency --holdout docs/evaluation/answer_sufficiency_holdout_v1.jsonl --output docs/evaluation/runs/answer_sufficiency_holdout_v1_decisions_2026-12-11.json
```

Per-case verdicts (no question text or excerpts): [answer_sufficiency_holdout_v1_decisions_2026-12-11.json](answer_sufficiency_holdout_v1_decisions_2026-12-11.json).

| Holdout v1 | Gate allows answer path | Gate abstains |
| --- | ---: | ---: |
| Answerable (5) | 4 | 1 |
| Unanswerable (5) | 0 | 5 |

All 10 cases returned decisions; no verifier call was unavailable. `ASH-003` is the one false negative. It was rejected by the lexical coverage floor (2/7 question terms, 28.6%) before Ollama, although its draft label says the excerpt supports both cause and recovery. The gate was not retuned after this result. The earlier DEV/V2/M8 sets are development data; replaying the single identifier change against their saved model verdicts suggests one additional V2 answerable case passes, with no change in their observed negative verdicts, but this is not a fresh model run.

**Acceptance status:** Huy reviewed and approved the 10 holdout labels (`4/5` answerable pass with `5/5` negative abstention as the baseline for this first sufficiency slice). A later, separately authored holdout and authenticated API run (alongside answer synthesis and citation validation) are still needed before stronger quality or end-to-end claims.
