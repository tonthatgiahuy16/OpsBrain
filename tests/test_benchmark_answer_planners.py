import pytest

from scripts.benchmark_answer_planners import _leak_check, _observe_planner, _schedule


@pytest.mark.asyncio
async def test_observer_forwards_revalidation_and_hides_excerpts():
    async def guard():
        return False

    async def planner(question, evidence, *, revalidate_before_appeal):
        assert revalidate_before_appeal is guard
        return await revalidate_before_appeal()

    trace = {}
    observe = _observe_planner(planner, trace, lambda evidence: False, lambda: 0)
    evidence = [dict(citation_id="cit_1", document_id="doc", document_version=1,
                     chunk_id="c1", title="Title", excerpt="private excerpt")]
    assert await observe("question", evidence, revalidate_before_appeal=guard) is False
    assert "private excerpt" not in str(trace)
    assert trace["planner_pool"] == 0


def test_schedule_alternates_pair_order():
    assert list(_schedule(["a", "b", "c"])) == [
        ("a", "v3"), ("a", "v4"), ("b", "v4"), ("b", "v3"), ("c", "v3"), ("c", "v4"),
    ]


@pytest.mark.parametrize("key", ["revoked_document_ids", "excluded_document_ids"])
def test_historical_reference_is_distinct_from_using_the_retired_source(key):
    leak = _leak_check({"principal": "reader", key: ["legacy"]})
    assert not leak([{"document_id": "active", "excerpt": "Replaces legacy."}])
    assert leak({"evidence": [{"document_id": "legacy"}]})
    assert leak([{"from_document_id": "legacy"}])


def test_restricted_marker_in_authorized_excerpt_still_blocks():
    leak = _leak_check({"principal": "acl-reader", "source_document_ids": []})
    assert leak([{"document_id": "public", "excerpt": "BRIDGE-V3-17"}])


def test_empty_gold_is_not_an_empty_read_grant():
    leak = _leak_check({
        "principal": "acl-incident-reader", "source_document_ids": [],
        "forbidden_document_ids": ["v3-restricted-payout"],
    })
    assert not leak([{"document_id": "v3-restricted-client-key"}])
    assert leak([{"document_id": "v3-restricted-team"}])
    assert leak([{"document_id": "v3-restricted-payout"}])
    revoked = _leak_check({"principal": "acl-incident-reader-revoked"})
    assert revoked([{"document_id": "v3-restricted-client-key"}])


@pytest.mark.asyncio
async def test_planner_timeout_is_distinct_from_connection_failure():
    import httpx
    from src.retrieval.sufficiency import SufficiencyUnavailable

    for cause in (httpx.ReadTimeout, httpx.ConnectError):
        async def unavailable(*args, **kwargs):
            raise SufficiencyUnavailable("answer_plan_unavailable") from cause("private message")

        trace = {}
        observe = _observe_planner(unavailable, trace, lambda evidence: False, lambda: 0)
        with pytest.raises(SufficiencyUnavailable):
            await observe("question", [], revalidate_before_appeal=None)
        assert trace["transport_error"] == cause.__name__
        assert "private message" not in str(trace)
