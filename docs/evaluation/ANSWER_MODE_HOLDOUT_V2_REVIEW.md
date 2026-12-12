# Answer-mode holdout v2 — frozen manifest

Huy approved this 10-case gold set on 2026-12-12 for measuring answer sufficiency, generation on multi-part questions, and revoked-source handling. It is not an ACL evaluation set; all cases use `gold-eval-reader`. The set was frozen before its first answer-mode run and has not been used to tune code. The source is the synthetic `gold-vault` corpus; the case file is [`answer_mode_holdout_v2.jsonl`](answer_mode_holdout_v2.jsonl). Every label is `approved_by_huy`.

SHA-256 of the frozen JSONL: `37289fcc0f1e487eef91499e1fcde9892788f66e460050e1f33d8d46bfeed01a`.

| ID | Expected | Required fact or missing fact | Primary source |
| --- | --- | --- | --- |
| AH2-001 | Answer | Both rate-limit keys and fallback Redis prefix | `auth-gateway-v3-3-0-2026-11-19` |
| AH2-002 | Answer | 13 gates and retained 1500-second timeout | `mart-gate-runner-v2-4-1-2026-11-12` |
| AH2-003 | Answer | Both inventory tables and 60-second sweeper cadence | `inventory-worker` |
| AH2-004 | Answer | Input Kafka topic and DLQ topic | `notification-dispatcher` |
| AH2-005 | Answer | 7→30-day lookback and 250000→1000000 batch rows | `warehouse-etl-sync-v1-8-2-2026-11-06` |
| AH2-006 | Abstain | Production promotion time absent; source records staging only | `auth-gateway-v3-3-0-2026-11-19` |
| AH2-007 | Abstain | Gate count present; no new connection pool size | `mart-gate-runner-v2-4-1-2026-11-12` |
| AH2-008 | Abstain | Partition count and DLQ retention absent | `notification-dispatcher` |
| AH2-009 | Abstain | Reservation table present; partition count absent | `inventory-worker` |
| AH2-010 | Abstain | Exact two-word command exists only in a revoked runbook | `fraud-scoring-engine-stampede-runbook`; excluded `fraud-scoring-engine-cache-legacy-runbook` |

For `AH2-001` and `AH2-005`, the live API may retrieve both deployment and related incident notes. During E2E review, inspect retrieved and cited document IDs separately. Any later code change informed by this set's outcomes makes it development data.

The [first E2E run](runs/ANSWER_MODE_HOLDOUT_V2_E2E_2026-12-12.md) failed the answer-quality gate. The dataset and its hash remain frozen; the raw output is retained unchanged. Its failures have since informed code changes, so v2 is now development/regression data for the revised code.
