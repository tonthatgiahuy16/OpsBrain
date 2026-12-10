# Local data and evaluation scripts

Use a migrated database. The embedding worker also needs local Ollama. Select the loader for the corpus you want to evaluate; the three loaders target separate evaluation setups.

| Order | Script | Purpose |
| --- | --- | --- |
| 1 | [`load_sample_vault.py`](load_sample_vault.py) | Ingest and approve the 12 baseline `sample-vault` notes, then queue reindex work. |
| 1 (ACL setup) | [`load_acl_eval_vault.py`](load_acl_eval_vault.py) | Create `acl-eval-org` and its restricted fixtures and principals for ACL v0. |
| 1 (M8 setup) | [`load_gold_vault.py`](load_gold_vault.py) | Create `gold-eval-org`, ingest and approve the 12 baseline plus 95 expanded notes, and write evaluation tokens to a temporary directory. |
| 2 (if API jobs exist) | [`run_ingestion_workers.py`](run_ingestion_workers.py) | Process queued Markdown ingestion jobs from the API; the loaders above ingest directly, so they do not require this step. |
| 3 | [`run_reindex_workers.py`](run_reindex_workers.py) | Process queued chunk, embedding, full-text, and relationship reindex work in that order. |
| 4 | [`evaluate_vector_baseline.py`](evaluate_vector_baseline.py) | Query with a fixed strategy (`vector`, `hybrid`, or `hybrid_graph`) and write a raw run and metrics using the matching dataset and tokens. |

See the [evaluation datasets and reports](../docs/evaluation/README.md). These scripts write to the database or output files; select the intended local or test database before running them.
