# M7 Graph Retrieval Diagnostic (`hybrid` vs `hybrid_graph` on Option A) — 2026-12-10

## 1. Experimental Setup (Fixed Baseline)

- **Fixed dependencies:** `Option A` retrieval ([full_text_search.py](../../../src/retrieval/full_text_search.py), [hybrid.py](../../../src/retrieval/hybrid.py)), `gold-eval-org` corpus (`opsbrain_test`), Ollama `nomic-embed-text`, ACL, `top_k = 5`, `candidate_k = 20`.
- **Graph configuration inspected in [queries.py](../../../src/api/queries.py#L417-L463) & [graph.py](../../../src/retrieval/graph.py):** `max_depth = 2`, `max_documents = 5`, outgoing-only BFS (`DocumentRelationship.source_document_pk == source`) ordered alphabetically, `chunk_index = 0` (`LIMIT 1`), and unconditional slot replacement (`select_graph_expansion_hits`, `max_graph_slots = 2`, keeping `seeds[:3]` when `>= 2` novel graph docs exist).
- **Raw runs:**
  - `V2`: [option_a_eval_v2_hybrid_2026-12-10.json](option_a_eval_v2_hybrid_2026-12-10.json) vs [option_a_eval_v2_hybrid_graph_2026-12-10.json](option_a_eval_v2_hybrid_graph_2026-12-10.json) (`16` cases)
  - `M8`: [hybrid_m8_option_a_check_2026-12-10.json](hybrid_m8_option_a_check_2026-12-10.json) vs [hybrid_graph_m8_option_a_check_2026-12-10.json](hybrid_graph_m8_option_a_check_2026-12-10.json) (`65` cases)

## 2. Aggregate Results (`hybrid` vs `hybrid_graph`)

| Dataset | Strategy | DocR@5 | SecR@5 | AnyHit | CitDoc (proxy) | ACL leaks | Latency mean / p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `V2` (`16` cases) | `hybrid` (`Option A`) | `1.0000` (`17/17`) | `0.9412` (`16/17`) | `1.0000` | `0.3600` | `0` | `803.12ms` / `1136ms` |
| `V2` (`16` cases) | `hybrid_graph` | `1.0000` (`17/17`) | **`0.7647` (`13/17`)** (`-3`) | `1.0000` | `0.3067` | **`0`** | `911.94ms` / `1262ms` |
| `M8` (`65` cases) | `hybrid` (`Option A`) | `0.8608` (`68/79`) | `0.5102` (`50/98`) | `0.9535` | `0.5116` | `0` | `673.66ms` / `808ms` |
| `M8` (`65` cases) | `hybrid_graph` | **`0.8101` (`64/79`)** (`-4`) | **`0.4286` (`42/98`)** (`-8`) | `0.9302` | `0.4372` | **`0`** | `896.68ms` / `1149ms` |

Per-category breakdown (`hybrid` -> `hybrid_graph`):
- `V2 multi-hop` (`2`): DocR@5 `1.0000 -> 1.0000`, SecR@5 `0.7500 -> 0.5000`; `V2 semantic symptom` (`3`): DocR@5 `1.0000 -> 1.0000`, SecR@5 `1.0000 -> 0.3333`. All other `V2` categories stayed `1.0000 / 1.0000`.
- `M8 multi-hop` (`10`): DocR@5 `0.8438 -> 0.7500`, SecR@5 `0.4242 -> 0.3333`.
- `M8 exact identifier` (`10`): DocR@5 `0.8947 -> 0.8421`, SecR@5 `0.6667 -> 0.5714`.
- `M8 version-sensitive` (`10`): DocR@5 `0.9231 -> 0.9231`, SecR@5 `0.6471 -> 0.5294`.
- `M8 ACL-sensitive` (`12`): DocR@5 `0.8000 -> 0.8000`, SecR@5 `0.5714 -> 0.4286`.
- `M8 semantic symptom` (`10`): unchanged `0.8000 / 0.3500`.

## 3. Per-Case Multi-Hop Results and Failure Classification

| Case | `hybrid` Doc(Sec) | `hybrid_graph` Doc(Sec) | Delta | Failure classification & verified DB/trace cause |
| --- | ---: | ---: | ---: | --- |
| `OPT2-007` | `2/2 (1/2)` | `2/2 (0/2)` | `0 / -1` | **Graph chiếm slot của evidence đúng:** `order-api` và `auth-gateway` thay slot 4–5, đẩy `order-api-checkout-504-2026-11-24#Root cause` ở slot 4 ra ngoài. |
| `OPT2-008` | `2/2 (2/2)` | `2/2 (2/2)` | `0 / 0` | Không đổi: 2 tài liệu/section đúng giữ slot 1–2; graph chèn `inventory-worker` vào slot 4. |
| `GQ-033` | `3/3 (0/3)` | `2/3 (0/3)` | `-1 / 0` | **Graph chiếm slot của evidence đúng:** `auth-gateway` & `inventory-worker` đẩy `order-api-grpc-504-2026-11-08` (slot 4) ra ngoài; `order-api` qua graph chỉ lấy `#Summary`. |
| `GQ-034` | `2/3 (0/3)` | `3/3 (0/3)` | `+1 / 0` | **Chọn sai chunk:** Graph kéo được `billing-reconciler` (`monitors -> billing-reconciler`) vào slot 4, nhưng lấy `chunk_index=0` (`#Summary`) thay vì `#Architecture and dependencies`. |
| `GQ-035` | `3/3 (1/3)` | `2/3 (0/3)` | `-1 / -1` | **Graph chiếm slot của evidence đúng:** Graph chèn `warehouse-etl-sync` vào slot 5, đẩy `warehouse-etl-sync-v1-9-0-2026-11-18#Rollout Outcome` ra ngoài. |
| `GQ-036` | `3/3 (3/4)` | `3/3 (3/4)` | `0 / 0` | Không đổi: `notification-dispatcher` chỉ thay slot 5 vốn là chunk lặp không trúng section. |
| `GQ-037` | `3/3 (1/3)` | `3/3 (1/3)` | `0 / 0` | Không đổi: `auth-gateway` thay slot 5 không thuộc expected docs. |
| `GQ-058` | `3/4 (3/4)` | `2/4 (2/4)` | `-1 / -1` | **Graph chiếm slot + Cạnh ngược chưa duyệt (+ Thiếu seed):** Graph đẩy mất `auth-gateway-redis-miss-2026-11-04#Summary` (slot 5); thiếu `auth-gateway-session-triage-runbook` vì cạnh là `applies_to -> auth-gateway` (incoming vào `auth-gateway`). |
| `GQ-059` | `3/4 (2/4)` | `3/4 (2/4)` | `0 / 0` | **Cạnh ngược chưa duyệt (+ Thiếu seed):** Thiếu `inventory-worker-kafka-lag-alert` vì cạnh là `monitors -> inventory-worker` (incoming vào `inventory-worker`, còn `inventory-worker` có `OUT=[]`). |
| `GQ-060` | `2/3 (0/3)` | `1/3 (0/3)` | `-1 / 0` | **Graph chiếm slot + Cạnh ngược chưa duyệt (+ Thiếu seed):** Graph (`billing-reconciler`, `order-api`) đẩy mất `billing-reconciler-dup-webhook-alert` ở slot 4–5; thiếu `billing-reconciler-v5-1-0-2026-11-11` (`deploys -> billing-reconciler`, incoming). |
| `GQ-061` | `3/3 (2/3)` | `3/3 (1/3)` | `0 / -1` | **Graph chiếm slot của evidence đúng:** `warehouse-etl-sync` đẩy mất `warehouse-etl-sync-schema-drift-2026-10-20#Mitigation` ở slot 5. |
| `GQ-062` | `2/3 (2/3)` | `2/3 (2/3)` | `0 / 0` | **Cạnh ngược chưa duyệt (+ Thiếu seed):** Thiếu `notification-dispatcher-ext-504-alert` (`monitors -> notification-dispatcher`, incoming vào `notification-dispatcher`). |

### Non-multi-hop cases changed by `hybrid_graph`

- **Gained doc (`+1`):** `GQ-064` (`version-sensitive`, `1/2(1/2) -> 2/2(1/2)`) — graph thêm được `billing-reconciler` (`monitors`), nhưng **chọn sai chunk** (`#Summary` thay vì `#Operational notes`).
- **Evicted correct evidence (`graph chiếm slot`):** `OPT2-004` (`-1` sec), `OPT2-006` (`-1` sec), `GQ-025` (`-1` doc, `-1` sec), `GQ-041` (`-1` sec), `GQ-ACL-012` (`-1` sec), `GQ-052` (`-1` sec), `GQ-067` (`1/1(1/2) -> 0/1(0/2)` — mất toàn bộ evidence).

## 4. Priority Root Cause for Next M7 Slice

**Nguyên nhân ưu tiên số 1: `graph chiếm slot của evidence đúng`** (cơ chế thay thế vô điều kiện trong `select_graph_expansion_hits` / `queries.py` cấp tới 2 slot cuối từ BFS không xếp hạng theo câu hỏi).

- Đây là nguyên nhân trực tiếp gây **100% các ca tụt điểm** của `hybrid_graph` so với `hybrid` trên cả hai tập (`-4` doc và `-8` section ở M8; `-3` section ở V2), thậm chí làm hỏng cả các câu 1-tài-liệu đã đúng sẵn ở slot 4–5 (`GQ-025`, `GQ-041`, `GQ-067`, `OPT2-004`, `OPT2-006`).
- Cần xử lý việc **bảo vệ seed / chỉ chèn graph candidate khi có tín hiệu liên quan tới câu hỏi (hoặc chỉ kích hoạt/xếp hạng theo relevance + diversity)** *trước hoặc đồng thời* với việc mở cạnh ngược (`IN`) và chọn chunk liên quan: nếu mở cạnh ngược ngay khi vẫn giữ cơ chế thay slot vô điều kiện và duyệt BFS theo bảng chữ cái, các node dịch vụ có `10+` cạnh `IN` sẽ đẩy thêm nhiều seed đúng ra khỏi top-5.

## 5. Minimal Fix Applied: Non-Evicting Graph Slots

- **Change:** Updated `select_graph_expansion_hits` in [hybrid.py](../../../src/retrieval/hybrid.py#L26-L40) and [minimal-api.md](../../contracts/minimal-api.md#L538-L542) so graph expansion fills only empty slots (`len(seeds) < top_k`) and never evicts seeds when `top_k` seeds already exist.
- **Tests (`opsbrain_m8_suite_clean`):** Focused suite `40 passed in 17.80s`; full suite `333 passed, 5 skipped in 76.62s` (`5` concurrency tests skipped without `OPSBRAIN_CONCURRENCY_DATABASE_URL` — **chưa xác minh**), including `test_graph_slots_preserve_full_seeds_and_only_fill_empty_slots` and `test_hybrid_graph_api_preserves_five_seeds_and_fills_only_empty_slots_with_acl`.
- **Re-run results (`0` regressions vs `hybrid`, `0` ACL leaks):**
  - `V2` ([option_a_eval_v2_hybrid_graph_no_evict_2026-12-10.json](option_a_eval_v2_hybrid_graph_no_evict_2026-12-10.json)): `DocR@5 = 1.0000 (17/17)`, `SecR@5 = 0.9412 (16/17)`, latency `918.12ms / 2207ms` (khôi phục `OPT2-004`, `OPT2-006`, `OPT2-007`).
  - `M8` ([hybrid_graph_m8_no_evict_2026-12-10.json](hybrid_graph_m8_no_evict_2026-12-10.json)): `DocR@5 = 0.8608 (68/79)`, `SecR@5 = 0.5102 (50/98)`, latency `963.11ms / 1318ms` (khôi phục cả `10` ca từng bị chiếm slot: `GQ-025`, `033`, `035`, `041`, `GQ-ACL-012`, `052`, `058`, `060`, `061`, `067`; giữ đúng dự kiến `GQ-034` và `GQ-064` tạm trở về `2/3 (0/3)` và `1/2 (1/2)` như `hybrid` vì đã có `5` seed).
