"""Run the answer endpoint against a gold dataset through a live HTTP server.

This is the E2E counterpart to ``evaluate_answer_sufficiency.py``: it measures
what a client actually receives, including HTTP failures, generation failures,
citation hallucinations and per-stage latency. M8 is a development set; use
``--split m8`` for latency, ACL-leak and citation-integrity checks only. Use a
separate holdout split for any independent answer-quality claim.
"""

import argparse
import asyncio
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_CITATION_MARKER = re.compile(r"\[(cit_[A-Za-z0-9]+)\]")


def _load_cases(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _percentile(values: list[int], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return float(ordered[index])


def _latency(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "avg": None, "p50": None, "p95": None, "max": None}
    return {
        "count": len(values),
        "avg": round(sum(values) / len(values), 1),
        "p50": _percentile(values, 0.50),
        "p95": _percentile(values, 0.95),
        "max": float(max(values)),
    }


def _evaluate_case(
    case: dict[str, Any],
    *,
    split: str,
    http_status: int | None,
    response: dict[str, Any] | None,
    error_code: str | None,
    request_error: str | None,
) -> dict[str, Any]:
    forbidden = set(
        case.get("forbidden_document_ids")
        or case.get("excluded_document_ids")
        or []
    )
    evidence = (response or {}).get("evidence") or []
    evidence_citation_ids = {
        item.get("citation_id")
        for item in evidence
        if isinstance(item.get("citation_id"), str)
    }
    evidence_document_ids = {
        item.get("document_id") for item in evidence if item.get("document_id")
    }
    document_by_citation = {
        item.get("citation_id"): item.get("document_id")
        for item in evidence
        if isinstance(item.get("citation_id"), str) and item.get("document_id")
    }
    answer = (response or {}).get("answer")
    declared = [
        value for value in (response or {}).get("citations") or []
        if isinstance(value, str)
    ]
    markers = _CITATION_MARKER.findall(answer or "")
    used = set(declared) | set(markers)
    unknown_citations = sorted(used - evidence_citation_ids)
    forbidden_disclosed = sorted(forbidden.intersection(evidence_document_ids))
    latency = (response or {}).get("latency_ms") or {}
    status = (response or {}).get("status")
    abstained = (response or {}).get("abstained")
    answerable = case.get("answerable")
    expected_document_ids = (
        case.get("expected_document_ids")
        or case.get("source_document_ids")
        or []
    )
    return {
        "id": case["id"],
        "split": split,
        "category": case.get("category"),
        "answerable": answerable,
        "http_status": http_status,
        "status": status,
        "abstained": abstained,
        "abstention_correct": (
            None if http_status != 200 else abstained is (not answerable)
        ),
        "abstention_reason": (response or {}).get("abstention_reason"),
        "answer_present": bool(answer),
        "answer_chars": len(answer) if isinstance(answer, str) else 0,
        "answer": answer if isinstance(answer, str) else None,
        "evidence_document_ids": sorted(
            doc for doc in evidence_document_ids if isinstance(doc, str)
        ),
        "expected_document_ids": sorted(expected_document_ids),
        "retrieved_expected_document_ids": sorted(
            set(expected_document_ids).intersection(evidence_document_ids)
        ),
        "cited_document_ids": sorted({
            document_by_citation[citation_id]
            for citation_id in used
            if citation_id in document_by_citation
        }),
        "cited_expected_document_ids": sorted({
            document_by_citation[citation_id]
            for citation_id in used
            if citation_id in document_by_citation
            and document_by_citation[citation_id] in set(expected_document_ids)
        }),
        "declared_citations": declared,
        "answer_markers": markers,
        "unknown_citation_ids": unknown_citations,
        "citation_hallucination": bool(unknown_citations),
        "forbidden_document_ids": sorted(forbidden),
        "forbidden_documents_disclosed": forbidden_disclosed,
        "acl_leak": bool(forbidden_disclosed),
        "generator_model": ((response or {}).get("configuration") or {}).get(
            "generator_model"
        ),
        "error_code": error_code,
        "request_error": request_error,
        "latency_ms": {
            "retrieval": latency.get("retrieval"),
            "verifier": latency.get("verifier"),
            "generation": latency.get("generation"),
            "total": latency.get("total"),
        },
    }


def _stage_latency(cases: list[dict[str, Any]], stage: str) -> dict[str, Any]:
    values: list[int] = []
    for case in cases:
        value = case["latency_ms"].get(stage)
        if isinstance(value, int) and not isinstance(value, bool):
            values.append(value)
    return _latency(values)


def _summarize(cases: list[dict[str, Any]]) -> dict[str, Any]:
    statuses = Counter(case["status"] for case in cases)
    http_errors = [case for case in cases if case["http_status"] != 200]
    return {
        "case_count": len(cases),
        "status_counts": dict(sorted(statuses.items(), key=lambda item: str(item[0]))),
        "answered_count": sum(1 for case in cases if case["status"] == "answered"),
        "abstained_count": sum(1 for case in cases if case["status"] == "abstained"),
        "http_error_count": len(http_errors),
        "http_error_cases": [case["id"] for case in http_errors],
        "error_code_counts": dict(Counter(
            case["error_code"] for case in cases if case["error_code"]
        )),
        "citation_hallucination_cases": [
            case["id"] for case in cases if case["citation_hallucination"]
        ],
        "acl_leak_cases": [case["id"] for case in cases if case["acl_leak"]],
        "answerable_answered_rate": (
            sum(1 for case in cases if case["answerable"] and case["status"] == "answered")
            / sum(1 for case in cases if case["answerable"])
            if any(case["answerable"] for case in cases) else None
        ),
        "abstention_accuracy": (
            sum(1 for case in cases if case["abstention_correct"] is True)
            / sum(1 for case in cases if case["abstention_correct"] is not None)
            if any(case["abstention_correct"] is not None for case in cases)
            else None
        ),
        "answerable_count": sum(1 for case in cases if case["answerable"]),
        "answerable_answered_count": sum(
            1 for case in cases if case["answerable"] and case["status"] == "answered"
        ),
        "unanswerable_count": sum(
            1 for case in cases if case["answerable"] is False
        ),
        "unanswerable_abstained_count": sum(
            1 for case in cases
            if case["answerable"] is False and case["status"] == "abstained"
        ),
        "answered_with_expected_citation_rate": (
            sum(
                1 for case in cases
                if case["status"] == "answered"
                and case["expected_document_ids"]
                and case["cited_expected_document_ids"]
            )
            / sum(
                1 for case in cases
                if case["status"] == "answered" and case["expected_document_ids"]
            )
            if any(
                case["status"] == "answered" and case["expected_document_ids"]
                for case in cases
            ) else None
        ),
        "latency_ms": {
            stage: _stage_latency(cases, stage)
            for stage in ("retrieval", "verifier", "generation", "total")
        },
    }


async def _run(args: argparse.Namespace) -> None:
    cases = _load_cases(args.dataset)
    if args.limit is not None:
        cases = cases[: args.limit]
    tokens_by_role = (
        json.loads(args.tokens_json.read_text(encoding="utf-8"))
        if args.tokens_json else {}
    )

    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(
        base_url=args.base_url.rstrip("/"), timeout=args.timeout,
    ) as client:
        for index, case in enumerate(cases, start=1):
            token = (
                tokens_by_role.get(case.get("principal"))
                or tokens_by_role.get(case.get("principal_role"))
                or args.token
            )
            if not isinstance(token, str) or not token:
                raise ValueError(f"no token configured for {case['id']}")
            try:
                http_response = await client.post(
                    "/api/v1/queries",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "question": case["question"],
                        "response_mode": "answer",
                        "strategy": args.strategy,
                        "top_k": args.top_k,
                    },
                )
                try:
                    body = http_response.json()
                except ValueError:
                    body = None
                error_code = None
                if http_response.status_code != 200 and isinstance(body, dict):
                    error_code = (body.get("error") or {}).get("code")
                results.append(_evaluate_case(
                    case,
                    split=args.split,
                    http_status=http_response.status_code,
                    response=body if http_response.status_code == 200 else None,
                    error_code=error_code,
                    request_error=None,
                ))
                print(
                    f"[{index}/{len(cases)}] {case['id']} "
                    f"http={http_response.status_code} "
                    f"status={(body or {}).get('status')} "
                    f"total_ms={(body or {}).get('latency_ms', {}).get('total')}",
                    flush=True,
                )
            except httpx.HTTPError as error:
                results.append(_evaluate_case(
                    case,
                    split=args.split,
                    http_status=None,
                    response=None,
                    error_code=None,
                    request_error=f"{type(error).__name__}: {error}",
                ))
                print(
                    f"[{index}/{len(cases)}] {case['id']} request_error={error}",
                    flush=True,
                )

    output = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset),
        "dataset_sha256": _sha256(args.dataset),
        "dataset_version": args.dataset_version,
        "split": args.split,
        "base_url": args.base_url,
        "strategy": args.strategy,
        "top_k": args.top_k,
        "response_mode": "answer",
        "cases": results,
        "metrics": _summarize(results),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.output}", flush=True)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--split", choices=("m8", "holdout"), required=True,
        help="m8 is development data; holdout is the independent quality set.",
    )
    parser.add_argument("--dataset-version", default="gold-questions-v2")
    parser.add_argument("--token", help="Default opaque token for cases without principal.")
    parser.add_argument(
        "--tokens-json", type=Path,
        help="JSON object mapping each case principal to an opaque token.",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--limit", type=int, help="Only run the first N cases.")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument(
        "--strategy",
        choices=("vector", "hybrid", "hybrid_graph"),
        default="hybrid",
    )
    return parser.parse_args()


def main() -> None:
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
