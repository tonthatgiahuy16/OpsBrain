"""Compare archived F3 and current Option A on one dataset without DB writes.

This is a retrieval diagnostic, not the Query API evaluator: it omits audits,
response construction, and citation re-authorization. Keep the dataset frozen
and human-reviewed before interpreting its scores as an acceptance result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from sqlalchemy import cast, func, literal, select, text
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.authorization.acl import resolve_readable_document_pks
from src.config import get_settings
from src.ingestion.ollama_embeddings import OllamaEmbeddingClient
from src.models.storage import (
    Chunk, ChunkFullTextIndex, DerivedConfiguration, DerivedSet,
    Document, Organization, Principal,
)
from src.retrieval.full_text_search import (
    FullTextSearchHit, _authorized_full_text_filters,
    _join_authorized_full_text, build_full_text_query, full_text_top_k,
)
from src.retrieval.hybrid import reciprocal_rank_fusion
from src.retrieval.vector_search import vector_top_k


async def _s1_full_text_top_k(
    session, *, organization_id: UUID, allowed_document_pks: set[UUID],
    question: str, top_k: int,
) -> list[FullTextSearchHit]:
    """Reconstruct the frozen S1 source used by F3, with the same ACL filters."""
    query_text = build_full_text_query(question)
    if not query_text or not allowed_document_pks:
        return []
    cfg = cast(literal("english"), REGCONFIG)
    query = func.websearch_to_tsquery(cfg, query_text)
    score = func.ts_rank_cd(ChunkFullTextIndex.search_vector, query, 32)
    rows = (
        await session.execute(
            _join_authorized_full_text(
                select(
                    Chunk.id, Chunk.document_pk, DerivedSet.document_version_id,
                    Chunk.derived_set_id, score,
                ).select_from(ChunkFullTextIndex)
            )
            .where(
                *_authorized_full_text_filters(
                    organization_id=organization_id,
                    allowed_document_pks=allowed_document_pks,
                    full_text_configuration="english",
                ),
                ChunkFullTextIndex.search_vector.op("@@")(query),
            )
            .order_by(score.desc(), Chunk.id.asc())
            .limit(top_k)
        )
    ).all()
    return [
        FullTextSearchHit(
            chunk_id=row[0], document_pk=row[1], document_version_id=row[2],
            derived_set_id=row[3], score=float(row[4]),
        )
        for row in rows
    ]


def _case_result(case: dict, hits, chunk_details: dict) -> dict:
    evidence = []
    for hit in hits:
        document_id, heading_path = chunk_details[hit.chunk_id]
        evidence.append({
            "chunk_id": str(hit.chunk_id),
            "document_id": document_id,
            "section": f"{document_id}#{heading_path[-1]}" if heading_path else None,
            "vector_score": hit.vector_score,
            "full_text_score": hit.full_text_score,
            "rrf_score": hit.rrf_score,
        })
    expected_docs = set(case.get("expected_document_ids", []))
    expected_sections = set(case.get("expected_sections", []))
    forbidden = set(case.get("forbidden_document_ids", []))
    got_docs = {item["document_id"] for item in evidence}
    got_sections = {item["section"] for item in evidence}
    return {
        "id": case["id"], "category": case["category"],
        "expected_document_ids": sorted(expected_docs),
        "retrieved_expected_document_ids": sorted(expected_docs & got_docs),
        "expected_sections": sorted(expected_sections),
        "retrieved_expected_sections": sorted(expected_sections & got_sections),
        "forbidden_documents_disclosed": sorted(forbidden & got_docs),
        "evidence": evidence,
    }


def _summary(cases: list[dict]) -> dict:
    docs_expected = sum(len(c["expected_document_ids"]) for c in cases)
    sections_expected = sum(len(c["expected_sections"]) for c in cases)
    docs_found = sum(len(c["retrieved_expected_document_ids"]) for c in cases)
    sections_found = sum(len(c["retrieved_expected_sections"]) for c in cases)
    return {
        "case_count": len(cases),
        "document_recall_at_5": docs_found / docs_expected if docs_expected else None,
        "document_counts": [docs_found, docs_expected],
        "section_recall_at_5": sections_found / sections_expected if sections_expected else None,
        "section_counts": [sections_found, sections_expected],
        "acl_leakage_cases": [
            c["id"] for c in cases if c["forbidden_documents_disclosed"]
        ],
    }


async def compare(dataset: Path, *, organization_key: str) -> dict:
    cases = [
        json.loads(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    try:
        Session = async_sessionmaker(engine, expire_on_commit=False)
        async with Session() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            org = await session.scalar(
                select(Organization).where(Organization.organization_key == organization_key)
            )
            if org is None:
                raise ValueError(f"organization not found: {organization_key}")
            configurations = (
                await session.scalars(
                    select(DerivedConfiguration).where(
                        DerivedConfiguration.organization_id == org.id,
                        DerivedConfiguration.status == "active",
                    )
                )
            ).all()
            if len(configurations) != 1:
                raise ValueError("expected exactly one active configuration")
            configuration = configurations[0]
            principals = {
                principal.principal_key: principal.id
                for principal in (
                    await session.scalars(
                        select(Principal).where(Principal.organization_id == org.id)
                    )
                ).all()
            }
            acl = {
                key: await resolve_readable_document_pks(
                    session, organization_id=org.id, principal_id=principals[key]
                )
                for key in {case.get("principal") or "gold-eval-reader" for case in cases}
            }
            client = OllamaEmbeddingClient.from_settings(
                model=configuration.embedding_model,
                dimensions=configuration.embedding_dimensions,
            )
            results = {"f3": [], "option_a": []}
            for case in cases:
                allowed = acl[case.get("principal") or "gold-eval-reader"]
                embedding = (await client.embed_texts([case["question"]]))[0]
                vector_hits = await vector_top_k(
                    session, organization_id=org.id, allowed_document_pks=allowed,
                    query_embedding=embedding,
                    embedding_model=configuration.embedding_model,
                    embedding_model_revision=configuration.embedding_model_revision,
                    top_k=20,
                )
                vector_hits = [
                    hit for hit in vector_hits
                    if hit.score >= settings.QUERY_MIN_VECTOR_SCORE
                ]
                s1_hits = await _s1_full_text_top_k(
                    session, organization_id=org.id, allowed_document_pks=allowed,
                    question=case["question"], top_k=20,
                )
                option_a_hits = await full_text_top_k(
                    session, organization_id=org.id, allowed_document_pks=allowed,
                    question=case["question"],
                    full_text_configuration="english", top_k=20,
                )
                fused = {
                    "f3": reciprocal_rank_fusion(
                        vector_hits=vector_hits, full_text_hits=s1_hits, top_k=5,
                        vector_weight=1.0, full_text_weight=0.25,
                    ),
                    "option_a": reciprocal_rank_fusion(
                        vector_hits=vector_hits, full_text_hits=option_a_hits, top_k=5,
                        vector_weight=1.0, full_text_weight=1.0,
                    ),
                }
                chunk_ids = {hit.chunk_id for hits in fused.values() for hit in hits}
                detail_rows = (
                    await session.execute(
                        select(Chunk.id, Document.document_id, Chunk.heading_path)
                        .join(Document, Document.id == Chunk.document_pk)
                        .join(DerivedSet, DerivedSet.id == Chunk.derived_set_id)
                        .where(
                            Chunk.id.in_(chunk_ids),
                            Chunk.organization_id == org.id,
                            Chunk.document_pk.in_(allowed),
                            DerivedSet.is_active.is_(True),
                            Document.current_version_id == DerivedSet.document_version_id,
                        )
                    )
                ).all()
                details = {row[0]: (row[1], row[2]) for row in detail_rows}
                for name, hits in fused.items():
                    results[name].append(_case_result(case, hits, details))
            return {
                "run_at": datetime.now(timezone.utc).isoformat(),
                "dataset": str(dataset),
                "organization_key": organization_key,
                "embedding_model": configuration.embedding_model,
                "embedding_model_revision": configuration.embedding_model_revision,
                "top_k": 5,
                "candidate_k": 20,
                "read_only_transaction": True,
                "strategies": {
                    name: {"cases": items, "metrics": _summary(items)}
                    for name, items in results.items()
                },
            }
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--organization-key", default="gold-eval-org")
    args = parser.parse_args()
    result = asyncio.run(compare(args.dataset, organization_key=args.organization_key))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name, variant in result["strategies"].items():
        print(name, variant["metrics"])


if __name__ == "__main__":
    main()
