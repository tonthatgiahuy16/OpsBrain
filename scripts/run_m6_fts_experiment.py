"""Reproducible FTS diagnostic & dev/holdout experiment (read-only against PostgreSQL)."""

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.authorization.acl import resolve_readable_document_pks
from src.config import get_settings
from src.models.storage import (
    Chunk,
    ChunkFullTextIndex,
    DerivedSet,
    Document,
    DocumentVersion,
    Organization,
    Principal,
)

QUESTION_BOILERPLATE = frozenset(
    {
        "what", "which", "why", "how", "when", "where", "who", "should",
        "does", "did", "were", "was", "are", "is", "the", "and", "or",
        "for", "from", "with", "after", "before", "under", "during",
        "about", "into", "that", "this", "exact", "value", "values",
        "name", "names", "step", "steps", "findings", "recorded",
        "appeared", "caused", "triggered", "continue", "following",
        "active", "guidance", "replacing", "legacy", "restricted",
        "postmortem", "incident", "deployment", "runbook", "alert", "release",
    }
)


def extract_tokens(question: str) -> list[str]:
    raw = re.findall(r"[A-Za-z0-9_.:-]+", question)
    cleaned: list[str] = []
    seen: set[str] = set()
    for tok in raw:
        tok = tok.strip(".:-_")
        if len(tok) < 2:
            continue
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        cleaned.append(tok)
    return cleaned


def split_identifiers(tokens: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        is_ident = (
            "_" in tok
            or "-" in tok
            or ":" in tok
            or "." in tok
            or any(c.isdigit() for c in tok)
            or (tok.isupper() and len(tok) >= 2)
            or any(c.isupper() for c in tok[1:])
        )
        if is_ident:
            low = tok.lower()
            if low not in seen:
                seen.add(low)
                out.append(tok)
    return out


def build_or_text(tokens: list[str], *, drop_boilerplate: bool) -> str:
    kept = [
        tok
        for tok in tokens
        if not drop_boilerplate or tok.lower() not in QUESTION_BOILERPLATE
    ]
    return " OR ".join(kept or tokens)


async def run_fts_query(
    session: AsyncSession,
    *,
    organization_id,
    allowed_pks: set,
    strategy: str,
    question: str,
    top_k: int = 5,
    candidate_k: int = 20,
) -> tuple[str, int, list[dict[str, Any]]]:
    cfg = cast(literal("english"), REGCONFIG)
    tokens = extract_tokens(question)

    async def execute_tsquery(expr, *, use_ts_rank: bool, limit_n: int):
        rank_fn = (
            func.ts_rank(ChunkFullTextIndex.search_vector, expr, 32)
            if use_ts_rank
            else func.ts_rank_cd(ChunkFullTextIndex.search_vector, expr, 32)
        ).label("fts_score")
        stmt = (
            select(Chunk.id, Document.document_id, Chunk.heading_path, rank_fn)
            .join(
                Chunk,
                (Chunk.id == ChunkFullTextIndex.chunk_id)
                & (Chunk.derived_set_id == ChunkFullTextIndex.derived_set_id),
            )
            .join(DerivedSet, DerivedSet.id == ChunkFullTextIndex.derived_set_id)
            .join(Document, Document.id == Chunk.document_pk)
            .join(DocumentVersion, DocumentVersion.id == DerivedSet.document_version_id)
            .join(Organization, Organization.id == Document.organization_id)
            .where(
                ChunkFullTextIndex.organization_id == organization_id,
                ChunkFullTextIndex.full_text_configuration == "english",
                Chunk.organization_id == organization_id,
                Chunk.document_pk.in_(allowed_pks),
                DerivedSet.organization_id == organization_id,
                DerivedSet.is_active.is_(True),
                Document.organization_id == organization_id,
                Document.record_state == "active",
                Document.current_version_id == DerivedSet.document_version_id,
                DocumentVersion.organization_id == organization_id,
                DocumentVersion.document_pk == Document.id,
                DocumentVersion.document_status == "active",
                DocumentVersion.review_state == "approved",
                (
                    DocumentVersion.effective_from.is_(None)
                    | (DocumentVersion.effective_from <= func.now())
                ),
                (
                    DocumentVersion.effective_until.is_(None)
                    | (DocumentVersion.effective_until > func.now())
                ),
                Organization.status == "active",
                ChunkFullTextIndex.search_vector.op("@@")(expr),
            )
            .order_by(rank_fn.desc(), Chunk.id.asc())
            .limit(limit_n)
        )
        rows = (await session.execute(stmt)).all()
        tsq_str = await session.scalar(select(cast(expr, Text)))
        hits = [
            {
                "chunk_id": str(r[0]),
                "document_id": r[1],
                "section": f"{r[1]}#{r[2][-1]}" if r[2] else None,
                "score": float(r[3]),
            }
            for r in rows
        ]
        return tsq_str or "", hits

    if strategy == "S0_baseline_websearch":
        expr = func.websearch_to_tsquery(cfg, question)
        tsq_str, hits = await execute_tsquery(expr, use_ts_rank=False, limit_n=candidate_k)
        return tsq_str, len(hits), hits[:top_k]
    if strategy == "S1_or_all_tsrank_cd":
        expr = func.websearch_to_tsquery(cfg, build_or_text(tokens, drop_boilerplate=False))
        tsq_str, hits = await execute_tsquery(expr, use_ts_rank=False, limit_n=candidate_k)
        return tsq_str, len(hits), hits[:top_k]
    if strategy == "S2b_or_clean_tsrank_cd":
        expr = func.websearch_to_tsquery(cfg, build_or_text(tokens, drop_boilerplate=True))
        tsq_str, hits = await execute_tsquery(expr, use_ts_rank=False, limit_n=candidate_k)
        return tsq_str, len(hits), hits[:top_k]
    if strategy == "S2_or_clean_tsrank":
        expr = func.websearch_to_tsquery(cfg, build_or_text(tokens, drop_boilerplate=True))
        tsq_str, hits = await execute_tsquery(expr, use_ts_rank=True, limit_n=candidate_k)
        return tsq_str, len(hits), hits[:top_k]
    if strategy in ("S3_ident_first_fallback_or", "S4_plain_and_fallback_ident_or"):
        merged: list[dict[str, Any]] = []
        seen_chunks: set[str] = set()
        tsq_parts: list[str] = []
        if strategy == "S4_plain_and_fallback_ident_or":
            tsq0, hits0 = await execute_tsquery(
                func.plainto_tsquery(cfg, question), use_ts_rank=False, limit_n=candidate_k
            )
            tsq_parts.append(f"strict:{tsq0}")
            for h in hits0:
                if h["chunk_id"] not in seen_chunks:
                    seen_chunks.add(h["chunk_id"])
                    merged.append(h)
        if len(merged) < top_k:
            idents = split_identifiers(tokens)
            if idents:
                tsq1, hits1 = await execute_tsquery(
                    func.websearch_to_tsquery(cfg, " OR ".join(idents)),
                    use_ts_rank=True,
                    limit_n=candidate_k,
                )
                tsq_parts.append(f"ident:{tsq1}")
                for h in hits1:
                    if h["chunk_id"] not in seen_chunks:
                        seen_chunks.add(h["chunk_id"])
                        merged.append(h)
        if len(merged) < top_k:
            tsq2, hits2 = await execute_tsquery(
                func.websearch_to_tsquery(cfg, build_or_text(tokens, drop_boilerplate=True)),
                use_ts_rank=True,
                limit_n=candidate_k,
            )
            tsq_parts.append(f"fb:{tsq2}")
            for h in hits2:
                if h["chunk_id"] not in seen_chunks:
                    seen_chunks.add(h["chunk_id"])
                    merged.append(h)
        return " ; ".join(tsq_parts), len(merged), merged[:top_k]
    raise ValueError(f"unknown strategy: {strategy}")


async def run_split(dataset_path: Path, strategies: list[str]) -> dict[str, Any]:
    settings = get_settings()
    engine = create_async_engine(settings.MIGRATION_DATABASE_URL)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    cases = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary: dict[str, Any] = {
        "dataset": str(dataset_path),
        "case_count": len(cases),
        "strategies": {},
    }
    try:
        async with Session() as session:
            org = await session.scalar(
                select(Organization).where(Organization.organization_key == "gold-eval-org")
            )
            principals = {
                p.principal_key: p.id
                for p in (
                    await session.scalars(
                        select(Principal).where(Principal.organization_id == org.id)
                    )
                ).all()
            }
            acl_cache = {}
            for case in cases:
                pkey = case.get("principal") or "gold-eval-reader"
                pid = principals[pkey]
                if pid not in acl_cache:
                    acl_cache[pid] = await resolve_readable_document_pks(
                        session, organization_id=org.id, principal_id=pid
                    )
            for strategy in strategies:
                exp_docs = got_docs = exp_secs = got_secs = pre_nonzero = 0
                leaks = []
                case_rows = []
                for case in cases:
                    allowed = acl_cache[principals[case.get("principal") or "gold-eval-reader"]]
                    tsq, pre_cnt, top_hits = await run_fts_query(
                        session,
                        organization_id=org.id,
                        allowed_pks=allowed,
                        strategy=strategy,
                        question=case["question"],
                    )
                    if pre_cnt > 0:
                        pre_nonzero += 1
                    cited_docs = {h["document_id"] for h in top_hits}
                    cited_secs = {h["section"] for h in top_hits if h["section"]}
                    leaked = sorted(set(case.get("forbidden_document_ids", [])).intersection(cited_docs))
                    if leaked:
                        leaks.append({"id": case["id"], "leaked": leaked})
                    if case["answerable"]:
                        e_d = set(case["expected_document_ids"])
                        e_s = set(case.get("expected_sections", []))
                        exp_docs += len(e_d)
                        got_docs += len(e_d.intersection(cited_docs))
                        exp_secs += len(e_s)
                        got_secs += len(e_s.intersection(cited_secs))
                    case_rows.append(
                        {
                            "id": case["id"],
                            "category": case.get("category"),
                            "pre_count": pre_cnt,
                            "top_docs": [h["document_id"] for h in top_hits],
                            "doc_hit": (
                                len(set(case["expected_document_ids"]).intersection(cited_docs))
                                if case["answerable"]
                                else None
                            ),
                            "doc_exp": len(case["expected_document_ids"]) if case["answerable"] else None,
                            "sec_hit": (
                                len(set(case.get("expected_sections", [])).intersection(cited_secs))
                                if case["answerable"]
                                else None
                            ),
                            "sec_exp": len(case.get("expected_sections", [])) if case["answerable"] else None,
                            "leaked": leaked,
                            "tsquery": tsq,
                        }
                    )
                summary["strategies"][strategy] = {
                    "doc_recall_at_5": round(got_docs / exp_docs, 4) if exp_docs else None,
                    "doc_hits": f"{got_docs}/{exp_docs}",
                    "section_recall_at_5": round(got_secs / exp_secs, 4) if exp_secs else None,
                    "section_hits": f"{got_secs}/{exp_secs}",
                    "pre_fusion_nonzero_cases": f"{pre_nonzero}/{len(cases)}",
                    "acl_leakage_cases": leaks,
                    "cases": case_rows,
                }
    finally:
        await engine.dispose()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument(
        "--strategies",
        nargs="+",
        default=[
            "S0_baseline_websearch",
            "S1_or_all_tsrank_cd",
            "S2b_or_clean_tsrank_cd",
            "S2_or_clean_tsrank",
            "S3_ident_first_fallback_or",
            "S4_plain_and_fallback_ident_or",
        ],
    )
    parser.add_argument("--out", type=Path, required=False)
    args = parser.parse_args()
    res = asyncio.run(run_split(args.dataset, args.strategies))
    if args.out:
        args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    for name, data in res["strategies"].items():
        print(
            f"{name:32s} | docR@5={data['doc_recall_at_5']} ({data['doc_hits']}) "
            f"| secR@5={data['section_recall_at_5']} ({data['section_hits']}) "
            f"| pre>0={data['pre_fusion_nonzero_cases']} | leaks={len(data['acl_leakage_cases'])}"
        )


if __name__ == "__main__":
    main()
