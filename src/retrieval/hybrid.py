"""Deterministic Reciprocal Rank Fusion and bounded graph candidate scoring."""

import re
from dataclasses import dataclass
from typing import Sequence
from uuid import UUID

from sqlalchemy import cast, func, literal, select
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.storage import (
    Chunk,
    ChunkEmbedding,
    ChunkFullTextIndex,
    DerivedSet,
    Document,
    DocumentVersion,
    Organization,
)
from src.retrieval.full_text_search import (
    FullTextSearchHit,
    MIN_IDF_COVERAGE_RATIO,
    TS_RANK_TIEBREAK_WEIGHT,
    build_authorized_token_profile,
    build_weighted_match_expression,
)
from src.retrieval.graph import GraphPath
from src.retrieval.vector_search import VectorSearchHit


RRF_K = 60
VECTOR_RRF_WEIGHT = 1.0
FTS_RRF_WEIGHT = 1.0
GRAPH_RRF_WEIGHT = 0.10
GRAPH_CHUNK_FTS_WEIGHT = 0.25
GRAPH_CHUNK_HEADING_WEIGHT = 0.25
GRAPH_MAX_SEED_EVICTIONS = 1


@dataclass(frozen=True)
class HybridSearchHit:
    chunk_id: UUID
    document_pk: UUID
    document_version_id: UUID
    derived_set_id: UUID
    vector_score: float | None
    full_text_score: float | None
    rrf_score: float


def _implied_rank(
    *,
    chunk_id: UUID,
    score: float,
    rank_by_chunk: dict[UUID, int],
    hits: Sequence[VectorSearchHit | FullTextSearchHit],
) -> int:
    """Return 1-based rank in source hits or insertion position past candidate_k."""
    if chunk_id in rank_by_chunk:
        return rank_by_chunk[chunk_id]
    return sum(1 for hit in hits if hit.score > score) + 1


async def score_graph_expansion_chunks(
    session: AsyncSession,
    *,
    organization_id: UUID,
    allowed_document_pks: set[UUID],
    seed_document_pks: set[UUID],
    paths: list[GraphPath],
    question: str,
    query_embedding: Sequence[float],
    embedding_model: str,
    embedding_model_revision: str | None,
    full_text_configuration: str,
    min_vector_score: float,
    vector_hits: list[VectorSearchHit],
    full_text_hits: list[FullTextSearchHit],
) -> list[HybridSearchHit]:
    """Score active, authorized chunks inside expanded graph documents.

    Selects one best-matching chunk per novel graph document using cosine
    similarity plus ACL-bounded body/heading IDF match ratios, then assigns a
    real RRF score for slot competition whenever the selected chunk clears the
    vector or full-text candidate threshold.
    """
    novel_paths = [
        path
        for path in paths
        if path.document_pk not in seed_document_pks
        and path.document_pk in allowed_document_pks
    ]
    if not novel_paths:
        return []

    profile = await build_authorized_token_profile(
        session,
        organization_id=organization_id,
        allowed_document_pks=allowed_document_pks,
        question=question,
        full_text_configuration=full_text_configuration,
    )
    configuration = cast(literal(full_text_configuration), REGCONFIG)
    if profile is not None:
        or_query = func.websearch_to_tsquery(
            configuration, " OR ".join(profile.active_tokens)
        )
        matched_weight_expr = build_weighted_match_expression(
            tsvector_expr=ChunkFullTextIndex.search_vector,
            profile=profile,
            full_text_configuration=full_text_configuration,
        )
        heading_tsvector = func.to_tsvector(
            configuration, func.array_to_string(Chunk.heading_path, " ")
        )
        heading_weight_expr = build_weighted_match_expression(
            tsvector_expr=heading_tsvector,
            profile=profile,
            full_text_configuration=full_text_configuration,
        )
        ts_rank_expr = func.coalesce(
            func.ts_rank_cd(ChunkFullTextIndex.search_vector, or_query, 32),
            0.0,
        )
    else:
        matched_weight_expr = literal(0.0)
        heading_weight_expr = literal(0.0)
        ts_rank_expr = literal(0.0)

    similarity = (
        1.0 - ChunkEmbedding.embedding.cosine_distance(list(query_embedding))
    ).label("vector_score")
    rows = (
        await session.execute(
            select(
                Chunk.id,
                Chunk.document_pk,
                DerivedSet.document_version_id,
                DerivedSet.id,
                Chunk.chunk_index,
                similarity,
                matched_weight_expr.label("matched_weight"),
                heading_weight_expr.label("heading_weight"),
                ts_rank_expr.label("ts_rank"),
            )
            .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
            .join(DerivedSet, DerivedSet.id == ChunkEmbedding.derived_set_id)
            .join(Document, Document.id == Chunk.document_pk)
            .join(
                DocumentVersion,
                DocumentVersion.id == DerivedSet.document_version_id,
            )
            .join(Organization, Organization.id == Document.organization_id)
            .outerjoin(
                ChunkFullTextIndex,
                (ChunkFullTextIndex.chunk_id == Chunk.id)
                & (ChunkFullTextIndex.derived_set_id == Chunk.derived_set_id)
                & (ChunkFullTextIndex.organization_id == organization_id)
                & (
                    ChunkFullTextIndex.full_text_configuration
                    == full_text_configuration
                ),
            )
            .where(
                Chunk.organization_id == organization_id,
                Chunk.document_pk.in_([path.document_pk for path in novel_paths]),
                Chunk.document_pk.in_(allowed_document_pks),
                ChunkEmbedding.organization_id == organization_id,
                ChunkEmbedding.derived_set_id == DerivedSet.id,
                ChunkEmbedding.embedding_model == embedding_model,
                ChunkEmbedding.embedding_model_revision.is_not_distinct_from(
                    embedding_model_revision
                ),
                ChunkEmbedding.embedding_dimensions == len(query_embedding),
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
            )
        )
    ).all()

    rows_by_doc: dict[UUID, list[tuple]] = {}
    for row in rows:
        rows_by_doc.setdefault(row[1], []).append(row)

    vector_rank_by_chunk = {
        hit.chunk_id: rank for rank, hit in enumerate(vector_hits, start=1)
    }
    fts_rank_by_chunk = {
        hit.chunk_id: rank for rank, hit in enumerate(full_text_hits, start=1)
    }

    graph_hits: list[HybridSearchHit] = []
    for graph_rank, path in enumerate(novel_paths, start=1):
        doc_rows = rows_by_doc.get(path.document_pk)
        if not doc_rows:
            continue

        def _row_sort_key(row: tuple) -> tuple[float, float, int, str]:
            vec = float(row[5])
            mw = float(row[6] or 0.0)
            hmw = float(row[7] or 0.0)
            total_w = profile.total_weight if profile is not None else 0.0
            idf_ratio = (mw / total_w) if total_w > 0 else 0.0
            heading_ratio = (hmw / total_w) if total_w > 0 else 0.0
            selection_score = (
                vec
                + GRAPH_CHUNK_FTS_WEIGHT * idf_ratio
                + GRAPH_CHUNK_HEADING_WEIGHT * heading_ratio
            )
            return (-selection_score, -vec, int(row[4]), str(row[0]))

        best = min(doc_rows, key=_row_sort_key)
        chunk_id, doc_pk, ver_id, dset_id, _idx, raw_vec, raw_mw, _raw_hmw, raw_ts = best
        vec_score = float(raw_vec)
        mw_score = float(raw_mw or 0.0)
        ts_score = float(raw_ts or 0.0)
        total_w = profile.total_weight if profile is not None else 0.0
        idf_ratio = (mw_score / total_w) if total_w > 0 else 0.0
        eligible_fts_score = (
            mw_score + TS_RANK_TIEBREAK_WEIGHT * ts_score
            if total_w > 0 and idf_ratio >= MIN_IDF_COVERAGE_RATIO
            else None
        )
        passes_vector = vec_score >= min_vector_score
        if not passes_vector and eligible_fts_score is None:
            continue
        rrf_score = GRAPH_RRF_WEIGHT / (RRF_K + graph_rank)
        if passes_vector:
            v_rank = _implied_rank(
                chunk_id=chunk_id,
                score=vec_score,
                rank_by_chunk=vector_rank_by_chunk,
                hits=vector_hits,
            )
            rrf_score += VECTOR_RRF_WEIGHT / (RRF_K + v_rank)
        if eligible_fts_score is not None:
            f_rank = _implied_rank(
                chunk_id=chunk_id,
                score=eligible_fts_score,
                rank_by_chunk=fts_rank_by_chunk,
                hits=full_text_hits,
            )
            rrf_score += FTS_RRF_WEIGHT / (RRF_K + f_rank)

        graph_hits.append(
            HybridSearchHit(
                chunk_id=chunk_id,
                document_pk=doc_pk,
                document_version_id=ver_id,
                derived_set_id=dset_id,
                vector_score=vec_score,
                full_text_score=eligible_fts_score,
                rrf_score=rrf_score,
            )
        )
    return graph_hits


def select_graph_expansion_hits(
    *,
    seed_candidates: list[HybridSearchHit],
    graph_hits: list[HybridSearchHit],
    top_k: int,
    max_graph_slots: int,
    max_seed_evictions: int = GRAPH_MAX_SEED_EVICTIONS,
) -> list[HybridSearchHit]:
    """Fill empty slots or let scored graph hits compete for limited tail slots."""
    seeds = seed_candidates[:top_k]
    if max_graph_slots <= 0 or top_k <= 0:
        return seeds

    seed_documents = {hit.document_pk for hit in seeds}
    novel_graph_hits = [
        hit for hit in graph_hits
        if hit.document_pk not in seed_documents and hit.rrf_score > 0.0
    ]
    if not novel_graph_hits:
        return seeds

    remaining_slots = max(0, top_k - len(seeds))
    if remaining_slots > 0:
        ranked_novel = [
            hit
            for _, hit in sorted(
                enumerate(novel_graph_hits),
                key=lambda item: (-item[1].rrf_score, item[0], str(item[1].chunk_id)),
            )
        ]
        graph_limit = min(len(ranked_novel), max_graph_slots, remaining_slots)
        return seeds + ranked_novel[:graph_limit]

    evict_budget = min(max_seed_evictions, max_graph_slots, len(seeds))
    competing_graph = [hit for hit in novel_graph_hits if hit.rrf_score > 0.0]
    if evict_budget <= 0 or not competing_graph:
        return seeds

    protected_head = seeds[: len(seeds) - evict_budget]
    tail_seeds = seeds[len(seeds) - evict_budget :]
    # Dual-signal tail seeds (confirmed by both vector and FTS) stay protected;
    # the bounded graph bonus only challenges single-source tail slots.
    if all(
        hit.vector_score is not None and hit.full_text_score is not None
        for hit in tail_seeds
    ):
        return seeds
    non_dual_tail = [
        (idx, hit)
        for idx, hit in enumerate(tail_seeds)
        if hit.vector_score is None or hit.full_text_score is None
    ]
    protected_tail = [
        (idx, hit)
        for idx, hit in enumerate(tail_seeds)
        if hit.vector_score is not None and hit.full_text_score is not None
    ]
    competitors = [(0, idx, hit) for idx, hit in non_dual_tail] + [
        (1, idx, hit) for idx, hit in enumerate(competing_graph)
    ]
    competitors.sort(
        key=lambda item: (-item[2].rrf_score, item[0], item[1], str(item[2].chunk_id))
    )
    chosen_tail = competitors[: len(non_dual_tail)]
    if all(source_flag == 0 for source_flag, _, _ in chosen_tail):
        return seeds

    combined = (
        [(0, idx, hit) for idx, hit in enumerate(protected_head)]
        + [(0, len(protected_head) + idx, hit) for idx, hit in protected_tail]
        + chosen_tail
    )
    combined.sort(
        key=lambda item: (-item[2].rrf_score, item[0], item[1], str(item[2].chunk_id))
    )
    return [item[2] for item in combined]


_RULE_NAME = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b")
_RULE_FIELD = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*)?Rule(?:\*\*)?:[ \t]*[\x60]?([A-Za-z][A-Za-z0-9_]+)[\x60]?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


_RELEASE = re.compile(r"\bv\d+(?:\.\d+)+(?:-[\w.-]*\w)?\b", re.I)


def requested_setting_change(question: str) -> tuple[str, str] | None:
    versions = set(_RELEASE.findall(question))
    settings = set(_RULE_NAME.findall(question))
    if len(versions) == len(settings) == 1 and re.search(r"\bchange[ds]?\b", question, re.I):
        return versions.pop(), settings.pop()
    return None


def prioritize_setting_change(
    hits: list[HybridSearchHit], question: str, excerpts: dict[UUID, str], *, top_k: int,
) -> list[HybridSearchHit]:
    """Pair the leading release with its configuration delta in the same document."""
    requested = requested_setting_change(question)
    if not hits or not requested or top_k < 2:
        return hits[:top_k]
    version, setting = requested
    lead = hits[0]
    if version not in _RELEASE.findall(excerpts.get(lead.chunk_id, "")):
        return hits[:top_k]
    delta = re.compile(r"\b" + re.escape(setting) + r"\b[\x60 ]+from\s+\S+\s+to\s+\S+", re.I)
    for hit in hits:
        if hit.document_pk == lead.document_pk and delta.search(excerpts.get(hit.chunk_id, "")):
            if hit != lead:
                return [lead, hit, *(item for item in hits[1:] if item != hit)][:top_k]
            break
    return hits[:top_k]


def requested_alert_rules(question: str) -> set[str]:
    """Only consider explicit combinations of rule names and threshold/firing intent."""
    if not re.search(r"\b(?:thresholds?|ratios?|utilization|fires?|pages?|triggers?)\b", question, re.I):
        return set()
    names = set(_RULE_NAME.findall(question))
    return names if len(names) >= 2 else set()


def prioritize_rule_definitions(
    hits: list[HybridSearchHit], question: str, excerpts: dict[UUID, str], *, top_k: int,
) -> list[HybridSearchHit]:
    """Cover each named alert with its first authorized definition, retaining raw RRF scores."""
    needed = requested_alert_rules(question)
    if not needed or len(needed) > top_k:
        return hits[:top_k]
    definitions = []
    remaining = []
    for hit in hits:
        matches = needed.intersection(_RULE_FIELD.findall(excerpts.get(hit.chunk_id, "")))
        if matches:
            definitions.append(hit)
            needed.difference_update(matches)
        else:
            remaining.append(hit)
    if needed:
        return hits[:top_k]
    return (definitions + remaining)[:top_k]


def reciprocal_rank_fusion(
    *,
    vector_hits: list[VectorSearchHit],
    full_text_hits: list[FullTextSearchHit],
    top_k: int,
    vector_weight: float = VECTOR_RRF_WEIGHT,
    full_text_weight: float = FTS_RRF_WEIGHT,
) -> list[HybridSearchHit]:
    """Fuse source ranks without treating incomparable scores as additive."""
    if top_k < 1:
        raise ValueError("top_k must be positive")
    if vector_weight <= 0 or full_text_weight <= 0:
        raise ValueError("RRF weights must be positive")

    merged: dict[UUID, HybridSearchHit] = {}

    def add_hit(hit, rank: int, source: str, weight: float) -> None:
        contribution = weight / (RRF_K + rank)
        existing = merged.get(hit.chunk_id)
        if existing is None:
            merged[hit.chunk_id] = HybridSearchHit(
                chunk_id=hit.chunk_id,
                document_pk=hit.document_pk,
                document_version_id=hit.document_version_id,
                derived_set_id=hit.derived_set_id,
                vector_score=hit.score if source == "vector" else None,
                full_text_score=hit.score if source == "full_text" else None,
                rrf_score=contribution,
            )
            return
        if (
            existing.document_pk != hit.document_pk
            or existing.document_version_id != hit.document_version_id
            or existing.derived_set_id != hit.derived_set_id
        ):
            raise ValueError("candidate sources disagree about chunk provenance")
        merged[hit.chunk_id] = HybridSearchHit(
            chunk_id=existing.chunk_id,
            document_pk=existing.document_pk,
            document_version_id=existing.document_version_id,
            derived_set_id=existing.derived_set_id,
            vector_score=hit.score if source == "vector" else existing.vector_score,
            full_text_score=(
                hit.score if source == "full_text" else existing.full_text_score
            ),
            rrf_score=existing.rrf_score + contribution,
        )

    for rank, hit in enumerate(vector_hits, start=1):
        add_hit(hit, rank, "vector", vector_weight)
    for rank, hit in enumerate(full_text_hits, start=1):
        add_hit(hit, rank, "full_text", full_text_weight)

    return sorted(
        merged.values(),
        key=lambda hit: (-hit.rrf_score, str(hit.chunk_id)),
    )[:top_k]
