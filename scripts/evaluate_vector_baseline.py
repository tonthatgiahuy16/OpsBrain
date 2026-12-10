"""Run a fixed retrieval strategy through the minimal evidence endpoint."""

import argparse
import asyncio
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID


def _load_cases(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


async def _fetch_chunk_sections(chunk_ids: set[str]) -> dict[str, tuple[str, ...]]:
    """Resolve chunk UUID strings to their stored heading_path tuples.

    Enrichment uses the dedicated worker role. ``chunk_ids`` come only from an
    API response the principal already received, and this query reads metadata
    (``heading_path``) rather than content, so bypassing request-scoped RLS
    here does not widen the evaluated security surface.
    """
    from sqlalchemy import select

    from src.database import WorkerAsyncSessionLocal
    from src.models.storage import Chunk

    parsed_ids: list[UUID] = []
    for raw_id in chunk_ids:
        try:
            parsed_ids.append(UUID(raw_id))
        except ValueError:
            continue
    if not parsed_ids:
        return {}
    async with WorkerAsyncSessionLocal() as session:
        rows = await session.execute(
            select(Chunk.id, Chunk.heading_path).where(Chunk.id.in_(parsed_ids))
        )
        return {str(chunk_id): tuple(heading_path or ()) for chunk_id, heading_path in rows}


def _resolve_section_ref(
    item: dict[str, Any],
    chunk_sections: dict[str, tuple[str, ...]] | None,
) -> str | None:
    """Build `<document_id>#<leaf_heading>` for an evidence item when heading_path is known."""
    document_id = item.get("document_id")
    if not isinstance(document_id, str) or not document_id:
        return None
    heading_path = item.get("heading_path")
    if not heading_path and chunk_sections and item.get("chunk_id"):
        heading_path = chunk_sections.get(str(item["chunk_id"]))
    if not heading_path:
        return None
    return f"{document_id}#{heading_path[-1]}"


def _detect_leakage_surfaces(
    evidence: list[dict[str, Any]],
    forbidden: set[str],
) -> tuple[list[str], list[str]]:
    """Return disclosed forbidden document IDs and the API response surfaces they appeared on."""
    if not forbidden:
        return [], []
    disclosed: set[str] = set()
    surfaces: set[str] = set()
    for item in evidence:
        doc_id = item.get("document_id")
        source_uri = item.get("source_uri") or ""
        if doc_id in forbidden:
            disclosed.add(doc_id)
            surfaces.add("evidence.document_id")
            if item.get("citation_id") is not None:
                surfaces.add("evidence.citation_id")
            if item.get("excerpt") is not None:
                surfaces.add("evidence.excerpt")
            if item.get("scores") is not None:
                surfaces.add("evidence.scores")
        for forbidden_id in forbidden:
            if forbidden_id and forbidden_id in source_uri:
                disclosed.add(forbidden_id)
                surfaces.add("evidence.source_uri")
        for hop in item.get("relationship_path") or []:
            for field in ("from_document_id", "to_document_id"):
                hop_doc = hop.get(field)
                if hop_doc in forbidden:
                    disclosed.add(hop_doc)
                    surfaces.add(f"evidence.relationship_path.{field}")
    return sorted(disclosed), sorted(surfaces)


def _evaluate_case(
    case: dict[str, Any],
    response: dict[str, Any],
    *,
    chunk_sections: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    expected = set(case["expected_document_ids"])
    expected_sections = set(case.get("expected_sections", []))
    evidence = response.get("evidence", [])
    cited = [item["document_id"] for item in evidence]
    retrieved_sections = [
        ref for item in evidence
        if (ref := _resolve_section_ref(item, chunk_sections)) is not None
    ]
    forbidden = set(case.get("forbidden_document_ids", []))
    retrieved_expected = sorted(expected.intersection(cited))
    retrieved_expected_sections = sorted(expected_sections.intersection(retrieved_sections))
    disclosed, leakage_surfaces = _detect_leakage_surfaces(evidence, forbidden)
    answerable = case["answerable"]
    abstained = response["abstained"]
    retrieval_abstention_expected = case.get("retrieval_abstention_expected")
    if answerable:
        retrieval_abstention_correct: bool | None = abstained is False
    elif retrieval_abstention_expected is True:
        retrieval_abstention_correct = abstained is True
    else:
        retrieval_abstention_correct = None

    # Measures answer-mode abstention expectation against question answerability
    # (kept alongside legacy ``abstention_correct`` for M8 comparability).
    abstention_correct = (
        None
        if case.get("allow_partial_public_evidence") and not answerable
        else abstained is (not answerable)
    )
    return {
        "id": case["id"],
        "category": case.get("category"),
        "answerable": answerable,
        "expected_document_ids": sorted(expected),
        "retrieved_expected_document_ids": retrieved_expected,
        "recall_at_k": len(retrieved_expected) / len(expected) if expected else None,
        "expected_sections": sorted(expected_sections),
        "retrieved_sections": retrieved_sections,
        "retrieved_expected_sections": retrieved_expected_sections,
        "section_recall_at_k": (
            len(retrieved_expected_sections) / len(expected_sections)
            if expected_sections else None
        ),
        "citation_correct": [document_id in expected for document_id in cited],
        "forbidden_document_ids": sorted(forbidden),
        "forbidden_documents_disclosed": disclosed,
        "leakage_surfaces": leakage_surfaces,
        "retrieval_abstention_correct": retrieval_abstention_correct,
        "abstention_correct": abstention_correct,
        "answerability_abstention_correct": abstention_correct,
        "response": response,
    }


def _group_metrics(cases: list[dict[str, Any]], *, top_k: int = 5) -> dict[str, Any]:
    answerable = [case for case in cases if case["answerable"]]
    retrieval_abstention_cases = [
        case for case in cases if case["retrieval_abstention_correct"] is not None
    ]
    abstention_cases = [
        case for case in cases if case["abstention_correct"] is not None
    ]
    expected_count = sum(len(case["expected_document_ids"]) for case in answerable)
    retrieved_count = sum(len(case["retrieved_expected_document_ids"]) for case in answerable)
    expected_section_count = sum(len(case["expected_sections"]) for case in answerable)
    retrieved_section_count = sum(len(case["retrieved_expected_sections"]) for case in answerable)
    citation_flags = [
        flag for case in answerable for flag in case["citation_correct"]
    ]
    answerability_accuracy = (
        sum(bool(case["abstention_correct"]) for case in abstention_cases)
        / len(abstention_cases)
        if abstention_cases else None
    )
    return {
        "case_count": len(cases),
        f"recall_at_{top_k}_document_level": (
            retrieved_count / expected_count if expected_count else None
        ),
        f"section_recall_at_{top_k}": (
            retrieved_section_count / expected_section_count
            if expected_section_count else None
        ),
        "answerable_cases_with_any_expected_evidence": (
            sum(bool(case["retrieved_expected_document_ids"]) for case in answerable)
            / len(answerable)
            if answerable else None
        ),
        "citation_accuracy_document_level": (
            sum(citation_flags) / len(citation_flags) if citation_flags else None
        ),
        "retrieval_abstention_accuracy": (
            sum(bool(case["retrieval_abstention_correct"]) for case in retrieval_abstention_cases)
            / len(retrieval_abstention_cases)
            if retrieval_abstention_cases else None
        ),
        "retrieval_abstention_case_count": len(retrieval_abstention_cases),
        "retrieval_abstention_negative_case_count": sum(
            1 for case in retrieval_abstention_cases if not case["answerable"]
        ),
        "abstention_accuracy": answerability_accuracy,
        "answerability_abstention_accuracy": answerability_accuracy,
        "answerability_abstention_case_count": len(abstention_cases),
        "acl_leakage_cases": [
            case["id"] for case in cases if case["forbidden_documents_disclosed"]
        ],
    }


def _failed_case_ids(
    cases: list[dict[str, Any]],
    *,
    abstention_key: str = "abstention_correct",
) -> list[str]:
    failed: list[str] = []
    for case in cases:
        doc_miss = case["answerable"] and (
            len(case["retrieved_expected_document_ids"]) < len(case["expected_document_ids"])
        )
        section_miss = case["answerable"] and (
            len(case["retrieved_expected_sections"]) < len(case["expected_sections"])
        )
        if (
            case[abstention_key] is False
            or case["forbidden_documents_disclosed"]
            or doc_miss
            or section_miss
        ):
            failed.append(case["id"])
    return failed


def _metrics(cases: list[dict[str, Any]], *, top_k: int = 5) -> dict[str, Any]:
    summary = _group_metrics(cases, top_k=top_k)
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        if case.get("category"):
            by_category[str(case["category"])].append(case)
    if by_category:
        summary["metrics_by_category"] = {
            category: _group_metrics(group, top_k=top_k)
            for category, group in sorted(by_category.items())
        }
    summary["retrieval_failed_cases"] = _failed_case_ids(
        cases, abstention_key="retrieval_abstention_correct"
    )
    summary["failed_cases"] = _failed_case_ids(cases)
    return summary


async def _run_evaluation(args: argparse.Namespace) -> None:
    """Run HTTP requests and database enrichment on one event loop.

    ``TestClient`` owns a separate AnyIO loop. Combining it with a later
    ``asyncio.run`` leaves asyncpg connections tied to the closed loop, which
    breaks section enrichment after otherwise successful API calls.
    """
    from httpx import ASGITransport, AsyncClient

    from src.main import app

    tokens_by_role = (
        json.loads(args.tokens_json.read_text(encoding="utf-8"))
        if args.tokens_json else {}
    )
    cases = _load_cases(args.dataset)
    raw_responses: list[dict[str, Any]] = []
    chunk_ids: set[str] = set()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for case in cases:
            token = (
                tokens_by_role.get(case.get("principal"))
                or tokens_by_role.get(case.get("principal_role"))
                or args.token
            )
            if not isinstance(token, str) or not token:
                raise ValueError(f"no token configured for {case['id']}")
            http_response = await client.post(
                "/api/v1/queries",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "question": case["question"],
                    "response_mode": "evidence_only",
                    "strategy": args.strategy,
                    "top_k": args.top_k,
                },
            )
            http_response.raise_for_status()
            payload = http_response.json()
            raw_responses.append(payload)
            for item in payload.get("evidence", []):
                if item.get("chunk_id") and not item.get("heading_path"):
                    chunk_ids.add(str(item["chunk_id"]))

    chunk_sections = await _fetch_chunk_sections(chunk_ids) if chunk_ids else {}
    results = [
        _evaluate_case(case, payload, chunk_sections=chunk_sections)
        for case, payload in zip(cases, raw_responses, strict=True)
    ]

    output = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "dataset_version": args.dataset_version,
        "strategy": args.strategy,
        "response_mode": "evidence_only",
        "top_k": args.top_k,
        "cases": results,
        "metrics": _metrics(results, top_k=args.top_k),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset-version", default="gold-questions-v1")
    parser.add_argument("--token", help="Default opaque token for cases without principal_role.")
    parser.add_argument(
        "--tokens-json", type=Path,
        help="JSON object mapping each case principal_role to an opaque token.",
    )
    parser.add_argument(
        "--token-map", type=Path,
        help=(
            "JSON object mapping opaque token to principal UUID. Sets "
            "LOCAL_QUERY_TOKEN_MAP_JSON before the app is imported so the "
            "mapping never has to pass through shell quoting."
        ),
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--strategy",
        choices=("vector", "hybrid", "hybrid_graph"),
        default="vector",
        help="Fixed retrieval strategy; never compare runs with implicit auto selection.",
    )
    return parser.parse_args()


async def _main_async(args: argparse.Namespace) -> None:
    try:
        await _run_evaluation(args)
    finally:
        # The script creates process-local engines. Disposing them before the
        # loop closes also makes a failed run free of asyncpg loop warnings.
        from src.database import engine, worker_engine

        await worker_engine.dispose()
        await engine.dispose()


def main() -> None:
    args = _parse_args()
    if args.token_map is not None:
        os.environ["LOCAL_QUERY_TOKEN_MAP_JSON"] = args.token_map.read_text(
            encoding="utf-8"
        ).strip()
    asyncio.run(_main_async(args))


if __name__ == "__main__":
    main()
