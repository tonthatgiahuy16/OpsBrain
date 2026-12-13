from uuid import uuid4

import pytest

from src.retrieval.full_text_search import FullTextSearchHit
from src.retrieval.hybrid import (
    FTS_RRF_WEIGHT,
    HybridSearchHit,
    RRF_K,
    VECTOR_RRF_WEIGHT,
    reciprocal_rank_fusion,
)
from src.retrieval.vector_search import VectorSearchHit
from src.api.queries import _resolve_strategy


def _vector(chunk_id, document_pk, version_id, derived_set_id, score):
    return VectorSearchHit(chunk_id, document_pk, version_id, derived_set_id, score)


def _full_text(chunk_id, document_pk, version_id, derived_set_id, score):
    return FullTextSearchHit(chunk_id, document_pk, version_id, derived_set_id, score)


def test_rrf_fuses_rank_without_adding_incomparable_source_scores():
    document_id, version_id, set_id = uuid4(), uuid4(), uuid4()
    first, second = uuid4(), uuid4()
    fused = reciprocal_rank_fusion(
        vector_hits=[_vector(first, document_id, version_id, set_id, 0.51)],
        full_text_hits=[
            _full_text(second, document_id, version_id, set_id, 0.99),
            _full_text(first, document_id, version_id, set_id, 0.01),
        ],
        top_k=2,
    )
    assert [hit.chunk_id for hit in fused] == [first, second]
    assert fused[0].rrf_score == pytest.approx(
        VECTOR_RRF_WEIGHT / (RRF_K + 1) + FTS_RRF_WEIGHT / (RRF_K + 2)
    )
    assert fused[0].vector_score == 0.51
    assert fused[0].full_text_score == 0.01
    assert fused[1].vector_score is None
    assert fused[1].rrf_score == pytest.approx(FTS_RRF_WEIGHT / (RRF_K + 1))


def test_symmetric_rrf_places_fts_only_rank_one_into_top_5_when_vector_has_20_hits():
    assert VECTOR_RRF_WEIGHT == 1.0
    assert FTS_RRF_WEIGHT == 1.0
    doc_id, version_id, set_id = uuid4(), uuid4(), uuid4()
    vector_hits = [
        _vector(uuid4(), doc_id, version_id, set_id, 0.90 - idx * 0.01)
        for idx in range(20)
    ]
    fts_only = uuid4()
    fused = reciprocal_rank_fusion(
        vector_hits=vector_hits,
        full_text_hits=[_full_text(fts_only, doc_id, version_id, set_id, 5.5)],
        top_k=5,
    )
    assert len(fused) == 5
    assert fts_only in [hit.chunk_id for hit in fused]
    fts_hit = next(hit for hit in fused if hit.chunk_id == fts_only)
    assert fts_hit.vector_score is None
    assert fts_hit.full_text_score == 5.5


def test_rrf_rejects_mismatched_provenance_for_the_same_chunk():
    chunk_id, document_id, version_id, set_id = uuid4(), uuid4(), uuid4(), uuid4()
    with pytest.raises(ValueError, match="provenance"):
        reciprocal_rank_fusion(
            vector_hits=[_vector(chunk_id, document_id, version_id, set_id, 0.5)],
            full_text_hits=[_full_text(chunk_id, uuid4(), version_id, set_id, 1.0)],
            top_k=1,
        )


def test_auto_uses_vector_only_when_full_text_is_not_configured():
    assert _resolve_strategy("auto", full_text_configuration=None) == "vector"
    assert _resolve_strategy("auto", full_text_configuration="english") == "hybrid"


def test_graph_strategy_is_preserved_for_configuration_gate():
    assert _resolve_strategy(
        "hybrid_graph",
        full_text_configuration="english",
        relationship_extractor_version="frontmatter-v1",
    ) == "hybrid_graph"


def test_graph_slots_preserve_full_seeds_and_only_fill_empty_slots():
    from src.retrieval.hybrid import select_graph_expansion_hits

    documents = [uuid4() for _ in range(7)]
    version_id, set_id = uuid4(), uuid4()
    full_seeds = [
        HybridSearchHit(uuid4(), document_id, version_id, set_id, 0.8, None, 0.02)
        for document_id in documents[:5]
    ]
    graph_hits = [
        HybridSearchHit(uuid4(), documents[2], version_id, set_id, None, None, 0.0),
        HybridSearchHit(uuid4(), documents[5], version_id, set_id, 0.31, None, 0.017),
        HybridSearchHit(uuid4(), documents[6], version_id, set_id, None, None, 0.0),
    ]

    # When 5 seeds already fill top_k=5, graph must not evict any seed.
    assert (
        select_graph_expansion_hits(
            seed_candidates=full_seeds, graph_hits=graph_hits, top_k=5, max_graph_slots=2,
        )
        == full_seeds
    )

    # When fewer than top_k seeds exist, graph deduplicates against seeds and fills empty slots.
    partial_seeds = full_seeds[:3]
    selected = select_graph_expansion_hits(
        seed_candidates=partial_seeds, graph_hits=graph_hits, top_k=5, max_graph_slots=2,
    )
    assert [hit.chunk_id for hit in selected[:3]] == [
        hit.chunk_id for hit in partial_seeds
    ]
    assert [hit.document_pk for hit in selected] == [*documents[:3], documents[5]]


def test_graph_slots_protect_head_seeds_and_evict_at_most_tail_when_higher_rrf():
    from src.retrieval.hybrid import select_graph_expansion_hits

    documents = [uuid4() for _ in range(8)]
    version_id, set_id = uuid4(), uuid4()
    full_seeds = [
        HybridSearchHit(uuid4(), documents[0], version_id, set_id, 0.9, 10.0, 0.032),
        HybridSearchHit(uuid4(), documents[1], version_id, set_id, 0.85, 8.0, 0.030),
        HybridSearchHit(uuid4(), documents[2], version_id, set_id, 0.8, None, 0.016),
        HybridSearchHit(uuid4(), documents[3], version_id, set_id, 0.78, None, 0.0159),
        HybridSearchHit(uuid4(), documents[4], version_id, set_id, 0.75, None, 0.0155),
    ]
    # Exact tie or lower score never evicts seed#5.
    weak_or_tied = [
        HybridSearchHit(uuid4(), documents[5], version_id, set_id, 0.75, None, 0.0155),
        HybridSearchHit(uuid4(), documents[6], version_id, set_id, 0.70, None, 0.0150),
    ]
    assert (
        select_graph_expansion_hits(
            seed_candidates=full_seeds, graph_hits=weak_or_tied, top_k=5, max_graph_slots=2,
        )
        == full_seeds
    )

    # Stronger graph candidates can claim at most 1 tail slot; seeds[0..3] stay protected.
    stronger_graph = [
        HybridSearchHit(uuid4(), documents[5], version_id, set_id, 0.77, None, 0.0170),
        HybridSearchHit(uuid4(), documents[6], version_id, set_id, 0.76, None, 0.0168),
    ]
    competed = select_graph_expansion_hits(
        seed_candidates=full_seeds, graph_hits=stronger_graph, top_k=5, max_graph_slots=2,
    )
    assert len(competed) == 5
    assert {hit.document_pk for hit in competed} == {
        documents[0], documents[1], documents[2], documents[3], documents[5],
    }
    assert competed[2].document_pk == documents[5]
    assert [hit.rrf_score for hit in competed] == sorted(
        (hit.rrf_score for hit in competed), reverse=True
    )

    # Empty slots prefer higher-rrf novel graph hits deterministically.
    partial_selected = select_graph_expansion_hits(
        seed_candidates=full_seeds[:3],
        graph_hits=[stronger_graph[1], stronger_graph[0]],
        top_k=5,
        max_graph_slots=2,
    )
    assert [hit.document_pk for hit in partial_selected] == [
        documents[0], documents[1], documents[2], documents[5], documents[6],
    ]

    # Dual-signal tail seed (both vector and FTS) stays protected against graph bonus.
    dual_tail_seeds = [
        *full_seeds[:4],
        HybridSearchHit(uuid4(), documents[4], version_id, set_id, 0.72, 23.0, 0.0303),
    ]
    dual_graph = [
        HybridSearchHit(uuid4(), documents[5], version_id, set_id, 0.71, 20.0, 0.0307),
    ]
    assert (
        select_graph_expansion_hits(
            seed_candidates=dual_tail_seeds, graph_hits=dual_graph, top_k=5, max_graph_slots=2,
        )
        == dual_tail_seeds
    )


def test_multi_rule_question_prioritizes_exact_definitions_without_changing_scores():
    from src.retrieval.hybrid import prioritize_rule_definitions

    hits = [
        HybridSearchHit(uuid4(), uuid4(), uuid4(), uuid4(), 0.7, None, 1 / (61 + i))
        for i in range(6)
    ]
    excerpts = {
        hits[0].chunk_id: "Both cpu_usage_warning and db_load_critical fired.",
        hits[1].chunk_id: "Rule: db_load_critical_extra",
        hits[2].chunk_id: "Rule: cpu_usage_warning",
        hits[4].chunk_id: "- **Rule**: `db_load_critical`",
        hits[5].chunk_id: "Rule: cpu_usage_warning",
    }
    question = "When do cpu_usage_warning and db_load_critical fire?"
    result = prioritize_rule_definitions(hits, question, excerpts, top_k=3)
    assert result == [hits[2], hits[4], hits[0]]
    # Partial matches, single-rule questions and non-definition queries keep raw RRF.
    del excerpts[hits[4].chunk_id]
    assert prioritize_rule_definitions(hits, question, excerpts, top_k=3) == hits[:3]
    for other in ("When does cpu_usage_warning fire?", "Which incident mentions cpu_usage_warning and db_load_critical?"):
        assert prioritize_rule_definitions(hits, other, excerpts, top_k=3) == hits[:3]


def test_setting_change_prefers_same_deployment_as_exact_version():
    from src.retrieval.hybrid import prioritize_setting_change

    doc = uuid4()
    hits = [
        HybridSearchHit(uuid4(), pk, uuid4(), uuid4(), 0.7, None, 1 / (61 + i))
        for i, pk in enumerate([doc, uuid4(), uuid4(), doc])
    ]
    items = {
        hits[0].chunk_id: "Release v1.2.3 changed the window from 1 to 2.",
        hits[1].chunk_id: "Release v1.2.3-rc1 raised max_rows from 100 to 200.",
        hits[3].chunk_id: "Raised `max_rows` from 10 to 20.",
    }
    question = "In v1.2.3 how did the window and max_rows change?"
    assert prioritize_setting_change(hits, question, items, top_k=2) == [hits[0], hits[3]]
    items[hits[3].chunk_id] = "Raised max_rows_extra from 10 to 20."
    assert prioritize_setting_change(hits, question, items, top_k=2) == hits[:2]
