"""Reproducible comparison & per-case analysis for M6 Option A fusion runs."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path


def _load_run(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _latency_ms(case: dict) -> float:
    lat = case["response"].get("latency_ms")
    if isinstance(lat, dict):
        value = lat.get("total")
        if value is None:
            value = lat.get("retrieval")
        return float(value or 0.0)
    return float(lat or 0.0)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[index]


def summarize_run(label: str, path: Path) -> dict:
    run = _load_run(path)
    metrics = run["metrics"]
    cases = run["cases"]
    latencies = [_latency_ms(c) for c in cases]
    doc_hit = sum(len(c["retrieved_expected_document_ids"]) for c in cases)
    doc_exp = sum(len(c["expected_document_ids"]) for c in cases)
    sec_hit = sum(len(c["retrieved_expected_sections"]) for c in cases)
    sec_exp = sum(len(c["expected_sections"]) for c in cases)
    print(
        f"{label}: n={metrics['case_count']} | "
        f"DocR@5={metrics['recall_at_5_document_level']:.4f} ({doc_hit}/{doc_exp}) | "
        f"SecR@5={metrics['section_recall_at_5']:.4f} ({sec_hit}/{sec_exp}) | "
        f"AnyHit={metrics['answerable_cases_with_any_expected_evidence']:.4f} | "
        f"CitDoc={metrics['citation_accuracy_document_level']:.4f} | "
        f"ACL_leaks={len(metrics['acl_leakage_cases'])} | "
        f"lat_mean={sum(latencies)/len(latencies):.2f}ms lat_p95={_p95(latencies):.2f}ms"
    )
    return run


def print_per_case_comparison(title: str, runs: list[tuple[str, dict]]) -> None:
    print(f"\n=== {title} ===")
    by_id_maps = [(name, {c["id"]: c for c in r["cases"]}) for name, r in runs]
    all_ids = list(by_id_maps[0][1].keys())
    for cid in all_ids:
        parts = []
        cat = by_id_maps[0][1][cid].get("category", "")
        for name, cmap in by_id_maps:
            c = cmap[cid]
            hd = len(c["retrieved_expected_document_ids"])
            ed = len(c["expected_document_ids"])
            hs = len(c["retrieved_expected_sections"])
            es = len(c["expected_sections"])
            lk = len(c.get("forbidden_documents_disclosed", []))
            lat = _latency_ms(c)
            parts.append(f"{name}={hd}/{ed}({hs}/{es}) leak={lk} {lat:.0f}ms")
        print(f"  {cid:12s} [{cat:17s}] | " + " | ".join(parts))


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare M6 Option A runs against Vector and F3.")
    parser.add_argument("--root", type=Path, default=Path("."))
    args = parser.parse_args()
    runs_dir = args.root / "docs" / "evaluation" / "runs"

    dev_hyb = summarize_run("DEV_HYB_OPT_A", runs_dir / "dev_hybrid_option_a_2026-12-10.json")
    eval_vec = summarize_run("EVAL_OPT_A_VECTOR", runs_dir / "option_a_eval_vector_2026-12-10.json")
    eval_hyb = summarize_run("EVAL_OPT_A_HYBRID", runs_dir / "option_a_eval_hybrid_2026-12-10.json")
    m8_vec = summarize_run("M8_VECTOR", runs_dir / "vector_m8_fusion_check_2026-12-10.json")
    m8_f3 = summarize_run("M8_HYBRID_F3_025", runs_dir / "hybrid_m8_rrf025_check_2026-12-10.json")
    m8_opta = summarize_run("M8_HYBRID_OPT_A", runs_dir / "hybrid_m8_option_a_check_2026-12-10.json")

    print_per_case_comparison("DEV (16 cases)", [("optA", dev_hyb)])
    print_per_case_comparison("PARTIALLY REUSED EVAL (16 cases)", [("vec", eval_vec), ("optA", eval_hyb)])

    print("\n=== PARTIALLY REUSED EVAL BY CATEGORY ===")
    for cat, vm in sorted(eval_vec["metrics"]["metrics_by_category"].items()):
        hm = eval_hyb["metrics"]["metrics_by_category"][cat]
        print(
            f"  {cat:18s} (n={vm['case_count']}): "
            f"vec DocR@5={vm['recall_at_5_document_level']} SecR@5={vm['section_recall_at_5']} | "
            f"optA DocR@5={hm['recall_at_5_document_level']} SecR@5={hm['section_recall_at_5']} leaks={len(hm['acl_leakage_cases'])}"
        )

    print("\n=== M8 BY CATEGORY ===")
    for cat in sorted(m8_vec["metrics"]["metrics_by_category"]):
        vm = m8_vec["metrics"]["metrics_by_category"][cat]
        fm = m8_f3["metrics"]["metrics_by_category"][cat]
        om = m8_opta["metrics"]["metrics_by_category"][cat]
        print(
            f"  {cat:18s} (n={vm['case_count']}): "
            f"vec={vm['recall_at_5_document_level']}/{vm['section_recall_at_5']} | "
            f"F3={fm['recall_at_5_document_level']}/{fm['section_recall_at_5']} | "
            f"optA={om['recall_at_5_document_level']}/{om['section_recall_at_5']} leaks={len(om['acl_leakage_cases'])}"
        )

    print("\n=== M8 PER-CASE DELTAS (focus + any Doc/Sec delta across Vector / F3 / Option A) ===")
    mv = {c["id"]: c for c in m8_vec["cases"]}
    mf = {c["id"]: c for c in m8_f3["cases"]}
    mo = {c["id"]: c for c in m8_opta["cases"]}
    focus = {"GQ-036", "GQ-041", "GQ-059", "GQ-060", "GQ-062", "GQ-065", "GQ-026", "GQ-034", "GQ-048", "GQ-053", "GQ-061", "GQ-066"}
    for cid in mv:
        v, f, o = mv[cid], mf[cid], mo[cid]
        v_tup = (len(v["retrieved_expected_document_ids"]), len(v["retrieved_expected_sections"]))
        f_tup = (len(f["retrieved_expected_document_ids"]), len(f["retrieved_expected_sections"]))
        o_tup = (len(o["retrieved_expected_document_ids"]), len(o["retrieved_expected_sections"]))
        if o_tup != v_tup or o_tup != f_tup or cid in focus:
            ed = len(v["expected_document_ids"])
            es = len(v["expected_sections"])
            print(
                f"  {cid:10s} [{v.get('category'):17s}] "
                f"vec={v_tup[0]}/{ed}({v_tup[1]}/{es}) | "
                f"F3={f_tup[0]}/{ed}({f_tup[1]}/{es}) | "
                f"optA={o_tup[0]}/{ed}({o_tup[1]}/{es})"
            )


if __name__ == "__main__":
    main()
