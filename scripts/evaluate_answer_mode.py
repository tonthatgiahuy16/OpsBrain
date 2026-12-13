"""Run the answer endpoint against a gold dataset through a live HTTP server.

This is the E2E counterpart to ``evaluate_answer_sufficiency.py``: it measures
what a client actually receives, including HTTP failures, generation failures,
citation hallucinations and per-stage latency. M8 is a development set; use
``--split m8`` for latency, ACL-leak and citation-integrity checks only. Use a
separate holdout split for any independent answer-quality claim.

Attribution: every recorded request id is joined read-only with ``audit_events``
when ``--audit-dsn`` is given, so ``plan_reason`` and ``error_detail`` come from
the fixed enums the API already writes instead of matching events by order. On a
non-200 answer response the evaluator re-asks in ``evidence_only`` mode so
retrieval attribution is still recorded; disable with ``--skip-failure-evidence``.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import asyncpg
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
    request_id: str | None = None,
    audit: dict[str, Any] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    run: int = 1,
) -> dict[str, Any]:
    forbidden = {
        doc
        for key in ("forbidden_document_ids", "excluded_document_ids", "revoked_document_ids")
        for doc in case.get(key) or []
    }
    evidence_source = None
    if response is not None:
        evidence = (response or {}).get("evidence") or []
        evidence_source = "answer_response"
    else:
        evidence = evidence or []
        evidence_source = "evidence_only_rerun" if evidence else None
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
    # Error envelopes carry no latency; the audit event does.
    latency = (response or {}).get("latency_ms") or (audit or {}).get("latency_ms") or {}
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
        "run": run,
        "split": split,
        "category": case.get("category"),
        "answerable": answerable,
        "request_id": request_id,
        "http_status": http_status,
        "status": status,
        "abstained": abstained,
        "abstention_correct": (
            None if http_status != 200 else abstained is (not answerable)
        ),
        "abstention_reason": (response or {}).get("abstention_reason"),
        "plan_reason": (audit or {}).get("plan_reason"),
        "answer_present": bool(answer),
        "answer_chars": len(answer) if isinstance(answer, str) else 0,
        "answer": answer if isinstance(answer, str) else None,
        "evidence_count": len(evidence),
        "evidence_source": evidence_source,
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
        "error_detail": (audit or {}).get("error_detail"),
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


def _outcome_label(case: dict[str, Any]) -> str:
    status = case.get("status") or case.get("error_code") or "request_error"
    attribution = case.get("plan_reason") or case.get("error_detail")
    return f"{status}:{attribution}" if attribution else str(status)


def _stability(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """Report per-case outcomes across repeated runs, without merging reasons."""
    by_case: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        by_case.setdefault(case["id"], []).append(case)
    details = {
        case_id: {
            "outcomes": [_outcome_label(run) for run in runs],
            "stable": len({_outcome_label(run) for run in runs}) == 1,
        }
        for case_id, runs in by_case.items()
    }
    return {
        "case_count": len(details),
        "run_count": max((len(runs) for runs in by_case.values()), default=0),
        "stable_cases": [case_id for case_id, item in details.items() if item["stable"]],
        "unstable_cases": [
            case_id for case_id, item in details.items() if not item["stable"]
        ],
        "cases": details,
    }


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
        "plan_reason_counts": dict(Counter(
            case["plan_reason"] for case in cases if case.get("plan_reason")
        )),
        "model_abstained_count": sum(
            1 for case in cases
            if case.get("status") == "abstained"
            and case.get("plan_reason") == "model_unsupported"
        ),
        "guard_abstained_count": sum(
            1 for case in cases
            if case.get("status") == "abstained"
            and case.get("plan_reason")
            and case.get("plan_reason") != "model_unsupported"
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
                and set(case["expected_document_ids"]).issubset(case["cited_expected_document_ids"])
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


def _request_id(response: httpx.Response, body: Any) -> str | None:
    value = body.get("request_id") if isinstance(body, dict) else None
    if isinstance(value, str) and value:
        return value
    header = response.headers.get("X-Request-Id")
    return header if header else None


async def _failure_evidence(
    client: httpx.AsyncClient,
    case: dict[str, Any],
    token: str,
    args: argparse.Namespace,
) -> list[dict[str, Any]] | None:
    """Re-ask in evidence-only mode so a failed answer still has retrieval data."""
    try:
        response = await client.post(
            "/api/v1/queries",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "question": case["question"],
                "response_mode": "evidence_only",
                "strategy": args.strategy,
                "top_k": args.top_k,
            },
        )
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    evidence = body.get("evidence") if isinstance(body, dict) else None
    return evidence if isinstance(evidence, list) else None


async def _audit_attribution(
    dsn: str | None,
    request_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Read fixed audit classifications for the recorded request ids."""
    if not dsn or not request_ids:
        return {}
    url = dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    connection = await asyncpg.connect(url)
    try:
        rows = await connection.fetch(
            """
            SELECT request_id,
                   details->>'plan_reason' AS plan_reason,
                   details->>'error_detail' AS error_detail,
                   details->'latency_ms' AS latency_ms
            FROM audit_events
            WHERE request_id = ANY($1::text[])
            ORDER BY occurred_at
            """,
            sorted(set(request_ids)),
        )
    finally:
        await connection.close()
    merged: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = merged.setdefault(row["request_id"], {})
        if row["plan_reason"] and "plan_reason" not in entry:
            entry["plan_reason"] = row["plan_reason"]
        if row["error_detail"] and "error_detail" not in entry:
            entry["error_detail"] = row["error_detail"]
        if row["latency_ms"] and "latency_ms" not in entry:
            try:
                latency = json.loads(row["latency_ms"])
            except (TypeError, ValueError):
                latency = None
            if isinstance(latency, dict):
                entry["latency_ms"] = latency
    return merged


def _write_output(path: Path, output: dict[str, Any]) -> None:
    """Write atomically so a long repeated run keeps its finished attempts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _output(args: argparse.Namespace, results: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(args.dataset),
        "dataset_sha256": _sha256(args.dataset),
        "dataset_version": args.dataset_version,
        "split": args.split,
        "base_url": args.base_url,
        "strategy": args.strategy,
        "top_k": args.top_k,
        "response_mode": "answer",
        "repeats": args.repeats,
        "audit_attribution": bool(args.audit_dsn),
        "failure_evidence_capture": not args.skip_failure_evidence,
        "cases": results,
        "metrics": _summarize(results),
        "stability": _stability(results),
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
            for run in range(1, args.repeats + 1):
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
                    evidence = None
                    if (
                        http_response.status_code != 200
                        and not args.skip_failure_evidence
                    ):
                        evidence = await _failure_evidence(client, case, token, args)
                    results.append(_evaluate_case(
                        case,
                        split=args.split,
                        http_status=http_response.status_code,
                        response=body if http_response.status_code == 200 else None,
                        error_code=error_code,
                        request_error=None,
                        request_id=_request_id(http_response, body),
                        evidence=evidence,
                        run=run,
                    ))
                    print(
                        f"[{index}/{len(cases)} run {run}/{args.repeats}] {case['id']} "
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
                        run=run,
                    ))
                    print(
                        f"[{index}/{len(cases)} run {run}/{args.repeats}] "
                        f"{case['id']} request_error={error}",
                        flush=True,
                    )
                _write_output(args.output, _output(args, results))

    attribution: dict[str, dict[str, Any]] = {}
    if args.audit_dsn:
        try:
            attribution = await _audit_attribution(
                args.audit_dsn,
                [item["request_id"] for item in results if item["request_id"]],
            )
        except (asyncpg.PostgresError, OSError, ValueError) as error:
            print(
                f"audit join skipped: {type(error).__name__}: {error}", flush=True,
            )
    for result in results:
        audit = attribution.get(result["request_id"] or "")
        if not audit:
            continue
        result["plan_reason"] = audit.get("plan_reason")
        result["error_detail"] = audit.get("error_detail")
        fallback = audit.get("latency_ms") or {}
        result["latency_ms"] = {
            stage: (
                result["latency_ms"].get(stage)
                if result["latency_ms"].get(stage) is not None
                else fallback.get(stage)
            )
            for stage in ("retrieval", "verifier", "generation", "total")
        }

    output = _output(args, results)
    _write_output(args.output, output)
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
    parser.add_argument(
        "--repeats", type=int, default=1,
        help="Run each case N times to expose run-to-run instability.",
    )
    parser.add_argument(
        "--audit-dsn",
        default=os.environ.get("AUDIT_DATABASE_URL"),
        help=(
            "Read-only PostgreSQL DSN used to attach plan_reason, error_detail "
            "and verifier latency from audit_events. Defaults to "
            "AUDIT_DATABASE_URL; omit both to skip the join."
        ),
    )
    parser.add_argument(
        "--skip-failure-evidence", action="store_true",
        help="Do not re-ask in evidence_only mode after a non-200 answer response.",
    )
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
