from uuid import uuid4

import pytest

from src.retrieval.full_text_search import FullTextSearchHit
from src.retrieval.hybrid import HybridSearchHit, RRF_K, reciprocal_rank_fusion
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
    assert fused[0].rrf_score == pytest.approx(1 / (RRF_K + 1) + 1 / (RRF_K + 2))
    assert fused[0].vector_score == 0.51
    assert fused[0].full_text_score == 0.01
    assert fused[1].vector_score is None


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


def test_graph_slots_add_only_documents_absent_from_the_original_seed_list():
    from src.retrieval.hybrid import select_graph_expansion_hits

    documents = [uuid4() for _ in range(6)]
    version_id, set_id = uuid4(), uuid4()
    seeds = [
        HybridSearchHit(uuid4(), document_id, version_id, set_id, 0.8, None, 0.02)
        for document_id in documents[:5]
    ]
    graph_hits = [
        HybridSearchHit(uuid4(), document_id, version_id, set_id, None, None, 0.0)
        for document_id in (documents[4], documents[5])
    ]

    selected = select_graph_expansion_hits(
        seed_candidates=seeds, graph_hits=graph_hits, top_k=5, max_graph_slots=2,
    )

    assert [hit.document_pk for hit in selected] == [
        *documents[:4], documents[5],
    ]
    assert [hit.chunk_id for hit in selected[:4]] == [
        hit.chunk_id for hit in seeds[:4]
    ]
    assert select_graph_expansion_hits(
        seed_candidates=seeds,
        graph_hits=graph_hits[:1],
        top_k=5,
        max_graph_slots=2,
    ) == seeds
