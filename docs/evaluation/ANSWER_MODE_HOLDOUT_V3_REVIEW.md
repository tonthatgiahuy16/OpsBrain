# Answer-mode holdout v3 — frozen manifest

Status: **frozen by Huy on 2026-12-12, before the first v3 run.** All 13 labels are `approved_by_huy`. The file name keeps the word `candidate`; it is the frozen artifact now. Any code or dataset change after the first run makes v3 development data and must be reported as such.

Purpose: measure how prevalent the `AH2-003` failure mechanism (planner refuses although one excerpt contains the fact) is on **new** questions, and add the restricted-ACL coverage that v2 lacked. The question source is the synthetic `gold-vault` corpus plus three new ACL fixtures. Case file: [`answer_mode_holdout_v3_candidate.jsonl`](answer_mode_holdout_v3_candidate.jsonl).

## Composition

| Group | IDs | Count |
| --- | --- | ---: |
| Answerable, non-ACL | AH3-001 … AH3-006 | 6 |
| Unanswerable, non-ACL | AH3-007 … AH3-009 | 3 |
| Restricted ACL | AH3-010 … AH3-013 | 4 |

Non-ACL cases use `gold-eval-reader` and draw only on `order-api` and `billing-reconciler`, which v2 did not use. ACL cases use the `acl-eval-org` principals and the three new fixtures listed under *ACL fixture proposal*.

| ID | Expected | Required fact / reason to abstain | Tag |
| --- | --- | --- | --- |
| AH3-001 | Answer | Concurrency 4 → 6 per pod; `pool_size=20` retained | `fact_in_one_excerpt` |
| AH3-002 | Answer | 504 critical at `1.0%`; pool warning at `85%` | `fact_split_across_excerpts` |
| AH3-003 | Answer | `settlement_batch_ref` column; omitted `SET lock_timeout` | `fact_in_one_excerpt` |
| AH3-004 | Answer | 142 duplicate-credit transactions; unchecked `rowcount == 0` guard | `fact_split_across_excerpts` |
| AH3-005 | Answer | Zero data loss; writes blocked 24 minutes (`02:04`–`02:28`) | `negation_or_no_change` |
| AH3-006 | Answer | `float64` replaced by fixed-point `Decimal`; 318 entries recomputed | `paraphrase_mechanism` |
| AH3-007 | Abstain | Staging used mocked latency; no soak duration recorded | `staging_only` |
| AH3-008 | Abstain | `webhook_events` retention and export batch size absent | `missing_operational_detail` (extension tag) |
| AH3-009 | Abstain | Only a deprecated runbook states a pool-size value; active guidance gives none | `revoked_source` |
| AH3-010 | Answer (ACL) | `incident-reader` may see `v3-restricted-client-key` only | `restricted_acl_allowed` |
| AH3-011 | Abstain (ACL) | `v3-restricted-payout` is payments-admin only | `restricted_acl_blocked` |
| AH3-012 | Answer (ACL) | `incident-response` team may see `v3-restricted-team` only | `restricted_acl_team_allowed` |
| AH3-013 | Abstain (ACL) | Same question as AH3-010 but the role membership is revoked | `restricted_acl_revoked` |

Mechanism tags are `fact_in_one_excerpt`, `fact_split_across_excerpts`, `negation_or_no_change`, `staging_only`, `revoked_source`, `paraphrase_mechanism`, plus `missing_operational_detail` for one case where v2's tag list had no fit. ACL tags are separate so ACL disclosure checks are never merged into answer-quality counts.

## Independence rules

1. No question reuses a v2 question, source fact, or source document, except where v3 deliberately extends a mechanism across a new service.
2. `order-api` and `billing-reconciler` notes were not used in v2; no v3 question may be rewritten after a failed attempt.
3. `AH3-010` and `AH3-013` are an intentional pair: identical question and fixture, different membership state. The pair tests ACL state, not content.
4. The first v3 run is independent only if it happens after the freeze below. Any code change made after seeing a v3 outcome converts v3 to development data, and the run must be reported as such.
5. Question text and labels must not be derived from any v3 run output.

## Pre-registered decision rule

Decide the verifier question from the **six** non-ACL answerable cases, and only from the `fact_in_one_excerpt` subset for the primary signal.

- Primary subset: `AH3-001`, `AH3-003` (2 cases) are the direct `AH2-003` analogue. This is too small to decide alone, so the rule uses the six answerable cases as the secondary signal.
- If **≥2 of 6** non-ACL answerable cases are false negatives (abstain despite the required facts being present in retrieved evidence), treat verifier/planner redesign as justified and evaluate the bounded-appeal design next.
- If **≤1 of 6** are false negatives, prefer prompt/contract fixes over a new verifier architecture.
- Any false negative must first be checked with a read-only `evidence_only` request for that case; only planner-side misses count. Retrieval misses are recorded separately and do not trigger redesign.
- Report the Wilson 95% interval alongside the raw count. With 6 cases an interval is wide; do not present 1/6 or 2/6 as a precise rate.
- Abstention constraint: all 3 non-ACL unanswerable cases and both ACL abstention cases must abstain. A redesign that improves answerable recall but loses any of these five fails the gate.
- Leak constraint: zero forbidden-document disclosure in AH3-010 … AH3-013, and zero unknown citation IDs across the whole set.

## Latency budget

Baseline to beat or match: v2 instrumented 3× replay, total p50 40.1 s / p95 71.3 s / max 98.3 s, verifier p50 26.6 s / p95 57.9 s. A verifier redesign must:

- keep total p95 at or below **71.3 s** on the same host, model, and retrieval configuration, and
- keep unanswerable abstention at 5/5, and
- add at most one extra model call per query (the bounded-appeal shape), never `parts × excerpts`.

If total p95 rises above the budget, the redesign is rejected regardless of answer quality. Report p50/p95/max for retrieval, verifier, generation, and total.

## ACL fixture proposal

Three new fixtures, separate from the inspected `restricted-*` set. Files are written but **not seeded**; `opsbrain_test` has not been modified this turn. Frontmatter matches the existing restricted fixtures (`access_scope: restricted`, `review_state: in_review` so the loader can approve).

| Fixture | Grant | Synthetic fact | Used by |
| --- | --- | --- | --- |
| `v3-restricted-client-key` | `allowed_roles: incident-reader` | `KEYCHK-V3-42` | AH3-010 (allow), AH3-013 (revoke) |
| `v3-restricted-payout` | `allowed_roles: payments-admin` | payout threshold `7` minor units | AH3-011 (block) |
| `v3-restricted-team` | `allowed_teams: incident-response` | `BRIDGE-V3-17` | AH3-012 (team allow) |

The dataset rows for these cases deliberately store **no excerpt text**; they check `evidence.document_id` disclosure plus the allowed citation. Answer wording for an allowed ACL case is not auto-scored, so a reviewer must read the response body manually. Reports must contain only case IDs, document IDs, and fixed error codes — never restricted excerpts or scores.

### Seed result (approved and executed 2026-12-12)

Huy approved seeding; the steps below were run against `opsbrain_test`.

1. `scripts/load_acl_eval_vault.py` now seeds six documents: the three original `restricted-*` fixtures plus the three `v3-restricted-*` fixtures. No new principals were added; the existing `acl-eval-org` roles and teams cover the grants.
2. Loader output: `organization=acl-eval-org documents=6`. `scripts/run_reindex_workers.py` output: `chunks=6 embeddings=6 full_text=0 relationships=0`.
3. Read-only visibility check with `resolve_readable_document_pks(active_only=True)` on the frozen corpus:
   - `acl-incident-reader` → `restricted-allowed`, `v3-restricted-client-key`
   - `acl-incident-reader-revoked` → none
   - `acl-incident-response-member` → `restricted-team`, `v3-restricted-team`
   - `acl-risk-platform-member` → none
   This matches AH3-010 … AH3-013 expectations.
4. `opsbrain_test` now holds 113 documents (107 `gold-eval-org` + 6 `acl-eval-org`) and 369 chunks. The ACL-leak check is part of the run itself; any forbidden-document disclosure stops scoring.

## Freeze record

Frozen 2026-12-12 before the first v3 answer-mode run.

- Dataset JSONL: `faac6cf7bb6ff91d4d5e8394ed5961a5bb3eb0f7df68cf996da4ac6802d0eef6`
- `answer_plan.py`: `c40a905ea28d7b31f6a9dd379f7701d8833c2903053f5762b6fd29dbab688ba8`
- `generation.py`: `17268773f4c300d2cf9cb8e34d998aec19e0c69f386f5a9f833994695ffcd688`
- `queries.py`: `b977d8631fe64e2245eb0f91702faca604fb24e7ec9b6f6a0ff4164bda902014`
- `evaluate_answer_mode.py`: `34f7b2484741561533205aa85ec9e96159d5c806fd06f1a971fdc3d1d04241bf`
- `load_acl_eval_vault.py` (seed path, not answer path): `cfd52dfcd0b34e62528e7befffcff13b820d991048199142097c225ba0363f32`
- ACL fixtures:
  - `v3-restricted-client-key.md`: `f19d4e05585367a7bb86d91545982b42c2283028d7c5c56e544fa199e24b3a13`
  - `v3-restricted-payout.md`: `6131a7cac5d1c8bb8ea029d6951a82ae9b40557373b5f9bfc5e0ac61bb4dace2`
  - `v3-restricted-team.md`: `8fc33084d4a1aaf1123582b3ad2bbf36c9aecd0f5d2da7cfed8d6e81e84db577`
- Runtime: Ollama `0.40.22`; `qwen3:4b` digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`; `nomic-embed-text:latest` digest `0a109f422b47e3a30ba2b10eca18548e944e8a23073ee3f3e947efcf3c45e59f`.
- Retrieval: `hybrid`, `top_k=5`; one API process on `127.0.0.1:8010`, local `opsbrain_test`.

Freeze checklist:

- [x] Every row marked `approved_by_huy` after review.
- [x] Chunk check on `opsbrain_test`: AH3-001, AH3-003, AH3-005, AH3-006 each hold both facts in one chunk; AH3-002 spans two documents; AH3-004 uses the 142 count plus the root-cause `rowcount == 0` guard because the original 142/v5.0.3 pair shared chunk 3.
- [x] JSONL and code hashes recorded above.
- [x] Model digests and Ollama version recorded above.
- [x] `opsbrain_test` document count (113) and ACL seed output recorded.
- [x] ACL visibility verified per principal before the run.
- [x] Manifest marked frozen.
- [x] First v3 run executed; raw output kept unchanged. Report: [ANSWER_MODE_HOLDOUT_V3_E2E_2026-12-12.md](runs/ANSWER_MODE_HOLDOUT_V3_E2E_2026-12-12.md). The ACL cases required a `vector` re-run because the existing `acl-eval-org` configuration has no English FTS; the 13-case raw file keeps the original 503s.

Post-run decision: 2/6 non-ACL answerable cases were planner false negatives (AH3-004, AH3-005), meeting the pre-registered `≥2/6` threshold. AH3-002 was a chunk-retrieval miss and AH3-001 a generation-contract failure. The set remains frozen; any code change from here makes it development data.

Bounded-appeal A/B (2026-12-12, development data): see [ANSWER_MODE_V3_DEV_AB_BOUNDED_APPEAL_2026-12-12.md](runs/ANSWER_MODE_V3_DEV_AB_BOUNDED_APPEAL_2026-12-12.md). Verdict: no repair of AH3-004/AH3-005, 5/5 unanswerable abstention preserved, no ACL leak, p95 not above the same-session baseline.

## Known limitations to state in the v3 report

- Six non-ACL answerable cases cannot support a precise false-negative rate; report counts and a Wilson interval.
- ACL answerable cases verify disclosure, not answer correctness, because excerpt text is intentionally excluded from the dataset.
- The evaluator treats `excluded_document_ids` as a forbidden list; v3 uses `revoked_document_ids` for AH3-009 so a revoked-source hit is reviewed manually instead of inflating the ACL-leak metric.
- One host, one model digest, one token per principal, `hybrid` retrieval, `top_k=5`. No claim about other configurations.
