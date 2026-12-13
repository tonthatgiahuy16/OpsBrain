import json
from types import SimpleNamespace

import httpx
import pytest

from src.config import Settings, get_settings
from src.retrieval.answer_plan import (
    AnswerPlan,
    AnswerPlanInvalid,
    PlanAbstention,
    PlanPart,
    _parse_plan,
    missing_answer_parts,
    planner_version,
    plan_answer_sufficiency,
)


EVIDENCE = [
    {"citation_id": "cit_1", "title": "Inventory lag", "excerpt": "About 42,000 reservations were stranded."},
    {"citation_id": "cit_2", "title": "CI policy", "excerpt": "The reservation-replay CI job prevents recurrence."},
]


@pytest.fixture
def legacy_v3(monkeypatch):
    """Exercise rollback with the original two-field planner responses."""
    monkeypatch.setenv("ANSWER_PLAN_V4_ENABLED", "false")
    settings = Settings(_env_file=None, ANSWER_PLAN_APPEAL_ENABLED=True)
    assert planner_version(settings) == "v3"
    monkeypatch.setattr("src.retrieval.answer_plan.get_settings", lambda: settings)


@pytest.mark.asyncio
async def test_m8_defaults_use_one_verifier_call_on_partial_support(monkeypatch):
    from src.retrieval.generation import GENERATION_PROMPT_VERSION

    for key in (
        "OLLAMA_LLM_MODEL", "OLLAMA_VERIFIER_TIMEOUT_SECONDS", "OLLAMA_GENERATION_TIMEOUT_SECONDS",
        "ANSWER_PLAN_APPEAL_ENABLED", "ANSWER_PLAN_V4_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    monkeypatch.setattr("src.retrieval.answer_plan.get_settings", lambda: settings)
    calls = []

    def handle(request):
        calls.append(json.loads(request.content)["model"])
        return _plan_response([
            dict(index=1, relation="direct", citation_id="cit_1",
                 quote="42,000 reservations", anchor="42,000"),
            dict(index=2, relation="missing", citation_id="", quote="", anchor=""),
        ])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == ["qwen2.5:7b"]
    assert planner_version(settings) == "v4"
    assert GENERATION_PROMPT_VERSION == "v2"
    assert settings.OLLAMA_VERIFIER_TIMEOUT_SECONDS == 240
    assert settings.OLLAMA_GENERATION_TIMEOUT_SECONDS == 300
    assert settings.ANSWER_PLAN_APPEAL_ENABLED is False


@pytest.mark.asyncio
async def test_default_v4_uses_one_relation_and_only_authorized_citations(monkeypatch):
    monkeypatch.delenv("ANSWER_PLAN_V4_ENABLED", raising=False)
    settings = Settings(_env_file=None)
    assert planner_version(settings) == "v4"
    monkeypatch.setattr("src.retrieval.answer_plan.get_settings", lambda: settings)

    def handle(request):
        payload = json.loads(request.content)
        item = payload["format"]["properties"]["parts"]["items"]
        assert "supported" not in item["properties"]
        assert "supported" not in item["required"]
        assert "supported=" not in payload["prompt"]
        assert item["properties"]["citation_id"]["enum"] == ["", "cit_1", "cit_2"]
        return _plan_response([dict(index=1, relation="direct", citation_id="cit_1",
                                    quote="42,000 reservations", anchor="42,000")])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        plan = await plan_answer_sufficiency("How many reservations?", EVIDENCE, http_client=client)
    assert isinstance(plan, AnswerPlan)
    assert plan.citation_ids == ("cit_1",)


@pytest.mark.asyncio
@pytest.mark.parametrize(("override", "code"), [
    ({"citation_id": "cit_1, cit_2"}, "citation_unknown"),
    ({"citation_id": "cit_9"}, "citation_unknown"),
    ({"supported": False}, "schema"),
    ({"relation": "unknown"}, "relation"),
    ({"relation": "missing", "anchor": None}, "fields_type"),
])
async def test_v4_rejects_invalid_output_even_if_schema_is_ignored(monkeypatch, override, code):
    monkeypatch.setattr(get_settings(), "ANSWER_PLAN_V4_ENABLED", True)
    part = dict(index=1, relation="direct", citation_id="cit_1",
                quote="42,000 reservations", anchor="42,000")
    transport = httpx.MockTransport(lambda _: _plan_response([part | override]))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        with pytest.raises(AnswerPlanInvalid, match=f"answer_plan_invalid_{code}$"):
            await plan_answer_sufficiency("How many reservations?", EVIDENCE, http_client=client)


@pytest.mark.asyncio
@pytest.mark.parametrize("relation", ["missing", "contradicted", "wrong_scope", "reference_only"])
async def test_v4_negative_relation_cannot_authorize_a_related_anchor(monkeypatch, relation):
    monkeypatch.setattr(get_settings(), "ANSWER_PLAN_V4_ENABLED", True)
    part = dict(index=1, relation=relation, citation_id="cit_1",
                quote="42,000 reservations", anchor="42,000")
    transport = httpx.MockTransport(lambda _: _plan_response([part]))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        plan = await plan_answer_sufficiency("How many reservations?", EVIDENCE, http_client=client)
    assert plan is PlanAbstention.MODEL


@pytest.mark.asyncio
async def test_v4_appeal_only_requests_the_rejected_index(monkeypatch):
    monkeypatch.setattr(get_settings(), "ANSWER_PLAN_V4_ENABLED", True)
    monkeypatch.setattr(get_settings(), "ANSWER_PLAN_APPEAL_ENABLED", True)

    def handle(request):
        body = json.loads(request.content)
        schema = body["format"]["properties"]["parts"]["items"]
        assert schema["properties"]["citation_id"]["enum"] == ["", "cit_1", "cit_2"]
        assert "supported" not in schema["properties"]
        requested = json.loads(body["prompt"].splitlines()[-1])["requested"]
        if len(requested) == 2:
            return _plan_response([
                dict(index=1, relation="direct", citation_id="cit_1",
                     quote="42,000 reservations", anchor="42,000"),
                dict(index=2, relation="missing", citation_id="", quote="", anchor=""),
            ])
        assert [q["index"] for q in requested] == [2]
        return _plan_response([dict(index=2, relation="direct", citation_id="cit_2",
                                    quote="reservation-replay CI job", anchor="reservation-replay")])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)
    assert isinstance(result, AnswerPlan)
    assert result.citation_ids == ("cit_1", "cit_2")


@pytest.mark.asyncio
async def test_multi_part_question_requires_support_for_each_part(legacy_v3):
    question = "How many reservations were stranded, and which CI job prevented recurrence?"
    payload = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        {"index": 2, "relation": "missing", "supported": False, "citation_id": "", "quote": "", "anchor": ""},
    ]}
    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"response": json.dumps(payload)})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        plan = await plan_answer_sufficiency(question, EVIDENCE, http_client=client)

    assert plan is PlanAbstention.MODEL
    # The single negative part triggers exactly one focused appeal; when the
    # appeal repeats the refusal, the original abstention stands.
    assert len(requests) == 2
    assert requests[0]["options"]["num_predict"] == 512
    assert "which CI job prevented recurrence?" in requests[0]["prompt"]
    assert "citation_id" in requests[0]["prompt"]
    assert '"part_index": 2' in requests[1]["prompt"]
    assert requests[1]["format"]["properties"]["parts"]["maxItems"] == 1


@pytest.mark.asyncio
async def test_plan_selects_only_evidence_supporting_every_part(legacy_v3):
    question = "How many reservations were stranded, and which CI job prevented recurrence?"
    payload = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_2", "quote": "The reservation-replay CI job prevents recurrence.", "anchor": "reservation-replay"},
    ]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})),
        base_url="http://test",
    ) as client:
        plan = await plan_answer_sufficiency(question, EVIDENCE, http_client=client)

    assert plan is not None
    assert plan.citation_ids == ("cit_1", "cit_2")
    assert plan.anchors == ("42,000", "reservation-replay")
    assert plan.required_identifiers == ("42000", "reservation-replay")
    assert missing_answer_parts("42,000 reservations were stranded.", plan) == (2,)
    assert missing_answer_parts(
        "142,000 reservations were stranded. The reservation-replay-old job ran.",
        plan,
    ) == (1, 2)
    assert missing_answer_parts(
        "42,000 reservations were stranded. The reservation-replay job prevents recurrence.",
        plan,
    ) == ()


@pytest.mark.asyncio
async def test_ci_job_question_rejects_unrelated_bulk_sync_job(legacy_v3):
    question = "How many reservations were stranded, and which CI job prevented recurrence?"
    evidence = [{
        "citation_id": "cit_1", "title": "Inventory lag",
        "excerpt": "About 42,000 reservations were stranded. Paused the catalog bulk-sync job to relieve contention.",
    }]
    payload = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "Paused the catalog bulk-sync job to relieve contention.", "anchor": "catalog bulk-sync job"},
    ]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})),
        base_url="http://test",
    ) as client:
        assert await plan_answer_sufficiency(question, evidence, http_client=client) is PlanAbstention.ACRONYM


@pytest.mark.asyncio
async def test_plan_rejects_related_incident_that_does_not_match_requested_symptom(legacy_v3):
    question = "Why did fraud-scoring-engine keep serving outdated rules, and what restored current rules?"
    evidence = [
        {"citation_id": "cit_1", "title": "Redis feature cache stampede", "excerpt": "Rolled back fraud-scoring-engine to v3.0.0 to restore previous key namespace."},
        {"citation_id": "cit_2", "title": "Stale Rule-Cache Fallback Serving Outdated Rules", "excerpt": "The fallback served the last known rule snapshot. Updated the CA trust store and refreshed the rule-cache."},
    ]
    payload = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "Rolled back fraud-scoring-engine to v3.0.0", "anchor": "v3.0.0"},
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_2", "quote": "Updated the CA trust store", "anchor": "CA trust store"},
    ]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})),
        base_url="http://test",
    ) as client:
        assert await plan_answer_sufficiency(question, evidence, http_client=client) is PlanAbstention.TERMS


@pytest.mark.asyncio
async def test_plan_requires_both_exact_keys_in_a_single_question_part(legacy_v3):
    question = "Which two rate-limit configuration keys were added?"
    evidence = [{
        "citation_id": "cit_1", "title": "Rate limit deployment",
        "excerpt": "Added `RATE_LIMIT_BURST_CAPACITY` and `RATE_LIMIT_REFILL_PER_SEC`.",
    }]
    payload = {"parts": [{
        "index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
        "quote": "Added `RATE_LIMIT_BURST_CAPACITY` and `RATE_LIMIT_REFILL_PER_SEC`.",
        "anchor": "RATE_LIMIT_BURST_CAPACITY, RATE_LIMIT_REFILL_PER_SEC",
    }]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})),
        base_url="http://test",
    ) as client:
        plan = await plan_answer_sufficiency(question, evidence, http_client=client)

    assert plan is not None
    assert plan.anchors == ("RATE_LIMIT_BURST_CAPACITY", "RATE_LIMIT_REFILL_PER_SEC")
    assert missing_answer_parts("RATE_LIMIT_BURST_CAPACITY is configured.", plan) == (1,)


def test_coverage_requires_technical_values_without_verbatim_conceptual_phrases():
    plan = AnswerPlan((
        PlanPart(1, "cit_1", "The last known snapshot was served.", "serving the last known snapshot"),
        PlanPart(2, "cit_1", "The batch size was 250000.", "250000"),
    ))
    assert missing_answer_parts("The old snapshot remained active; the batch size was 250000.", plan) == ()
    assert missing_answer_parts("The old snapshot remained active.", plan) == (2,)


@pytest.mark.asyncio
async def test_invalid_plan_is_distinct_from_unavailable_model(legacy_v3):
    evidence = [{"citation_id": "cit_1", "title": "T", "excerpt": "Fact A"}]
    payload = {"parts": [{
        "index": 1, "relation": "direct", "supported": True, "citation_id": "cit_9",
        "quote": "Fact A", "anchor": "Fact A",
    }]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})),
        base_url="http://test",
    ) as client:
        with pytest.raises(AnswerPlanInvalid, match="answer_plan_invalid_citation_unknown"):
            await plan_answer_sufficiency("What is Fact A?", evidence, http_client=client)


@pytest.mark.parametrize(("decision", "expected_code"), [
    ({"parts": "bad"}, "answer_plan_invalid_schema"),
    ({"parts": []}, "answer_plan_invalid_part_count"),
    ({"parts": [{"index": 2, "relation": "missing", "supported": False}]}, "answer_plan_invalid_part_index"),
    ({"parts": [{"index": 1, "supported": "yes"}]}, "answer_plan_invalid_supported_flag"),
    ({"parts": [{"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_9", "quote": "Fact A", "anchor": "Fact A"}]}, "answer_plan_invalid_citation_unknown"),
    ({"parts": [{"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1", "quote": "Fact A", "anchor": "different fact"}]}, "answer_plan_invalid_anchor_not_in_excerpt"),
])
def test_parse_plan_exposes_only_fixed_classification_code(decision, expected_code):
    evidence = [{"citation_id": "cit_1", "title": "T", "excerpt": "Fact A"}]
    with pytest.raises(AnswerPlanInvalid) as caught:
        _parse_plan(decision, ("What is Fact A?",), evidence)
    assert caught.value.code == expected_code
    assert str(caught.value) == expected_code


@pytest.mark.asyncio
@pytest.mark.parametrize(("response", "expected_code"), [
    (httpx.Response(200, text="not-json"), "answer_plan_invalid_response_envelope_json"),
    (httpx.Response(200, json={"other": "value"}), "answer_plan_invalid_response_field"),
    (httpx.Response(200, json={"response": "not-json"}), "answer_plan_invalid_model_json"),
    (httpx.Response(200, json={"done_reason": "length", "response": "{"}), "answer_plan_invalid_truncated"),
    (httpx.Response(200, json={"done_reason": "stop", "response": "{"}), "answer_plan_invalid_model_json"),
])
async def test_plan_response_json_failures_have_distinct_safe_codes(response, expected_code):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: response),
        base_url="http://test",
    ) as client:
        with pytest.raises(AnswerPlanInvalid) as caught:
            await plan_answer_sufficiency("What is Fact A?", EVIDENCE, http_client=client)
    assert caught.value.code == expected_code


def test_plan_error_never_exposes_unrecognized_reason():
    assert AnswerPlanInvalid("model text with a secret").code == "answer_plan_invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize("anchor", ["2", "250 workers"])
async def test_unsubstantiated_value_is_a_backend_refusal(legacy_v3, anchor):
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote="About 42,000 reservations were stranded.", anchor=anchor)
    response = httpx.Response(200, json={"response": json.dumps({"parts": [part]})})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: response), base_url="http://test",
    ) as client:
        result = await plan_answer_sufficiency("How many reservations?", EVIDENCE, http_client=client)
    assert result is PlanAbstention.ANCHOR


@pytest.mark.parametrize(("anchor", "reason"), [
    ("  ", "anchor_empty"), ("ab", "anchor_short"), ("!", "anchor_short"),
])
def test_short_anchor_diagnostics(anchor, reason):
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1", quote="13 gates", anchor=anchor)
    evidence = [dict(citation_id="cit_1", title="Gates", excerpt="13 gates")]
    with pytest.raises(AnswerPlanInvalid) as caught:
        _parse_plan({"parts": [part]}, ("How many gates?",), evidence)
    assert caught.value.code == f"answer_plan_invalid_{reason}"


@pytest.mark.parametrize("anchor", ["13", "7", "13, 7"])
def test_short_numbers_require_standalone_evidence(anchor):
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1", quote="13 gates", anchor=anchor)
    evidence = [dict(citation_id="cit_1", title="Gates", excerpt="13 gates with 7 checks")]
    assert _parse_plan({"parts": [part]}, ("How many gates?",), evidence)
    evidence[0]["excerpt"] = "113 gates with v7, 13.5, 7%, job_13 and 17 checks"
    with pytest.raises(AnswerPlanInvalid):
        _parse_plan({"parts": [part]}, ("How many gates?",), evidence)


@pytest.mark.parametrize("relation", ["missing", "contradicted", "wrong_scope", "reference_only"])
def test_related_quote_cannot_override_negative_relation(relation):
    excerpt = "13 gates retained a 1500-second timeout without altering connection pool sizing."
    evidence = [dict(citation_id="cit_1", title="Gates", excerpt=excerpt)]
    parts = [dict(index=i, relation=r, supported=True, citation_id="cit_1", quote=excerpt, anchor=a)
             for i, (r, a) in enumerate((("direct", "13"), (relation, "1500")), 1)]
    assert _parse_plan({"parts": parts}, ("How many gates?", "What was the updated pool limit?"), evidence) is PlanAbstention.RELATION


def test_new_size_with_explicit_value_is_supported():
    excerpt = "Deployed a new connection pool size of 16 connections."
    evidence = [dict(citation_id="cit_1", title="Settings", excerpt=excerpt)]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1", quote=excerpt, anchor="16")
    plan = _parse_plan({"parts": [part]}, ("What new connection pool size was deployed?",), evidence)
    assert plan is not None and plan.required_identifiers == ("16",)


@pytest.mark.asyncio
async def test_prose_anchor_cannot_stand_in_for_a_quantity_value(legacy_v3):
    question = (
        "How many mart gates did v2.4.1 refactor, and what new connection pool size "
        "was deployed?"
    )
    evidence = [{
        "citation_id": "cit_1",
        "title": "Mart Gate Runner v2.4.1 SQL Gate Optimization Rollout",
        "excerpt": (
            "Refactored full-table join predicates across 13 read-only mart reconciliation "
            "gates. Retained the existing 1500-second suite timeout "
            "(SQL_GATE_TIMEOUT_EXCEEDED) without altering connection pool sizing."
        ),
    }]
    payload = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "Refactored full-table join predicates across 13 read-only mart reconciliation gates.",
         "anchor": "13"},
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "without altering connection pool sizing",
         "anchor": "connection pool sizing"},
    ]}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"response": json.dumps(payload)})
        ),
        base_url="http://test",
    ) as client:
        result = await plan_answer_sufficiency(question, evidence, http_client=client)

    assert result is PlanAbstention.ANCHOR


def test_prose_anchor_still_supports_a_non_quantity_part():
    excerpt = "The mart gate runner owns reconciliation checks."
    evidence = [dict(citation_id="cit_1", title="Runner", excerpt=excerpt)]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=excerpt, anchor="reconciliation checks")
    plan = _parse_plan({"parts": [part]}, ("Which checks does the mart gate runner own?",), evidence)
    assert plan is not None
    assert plan.required_identifiers == ()


def test_numeric_anchor_must_be_a_standalone_value():
    evidence = [dict(citation_id="cit_1", title="Inventory lag",
                     excerpt="About 142,000 reservations were stranded.")]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote="About 142,000 reservations were stranded.", anchor="42,000")
    with pytest.raises(AnswerPlanInvalid) as caught:
        _parse_plan({"parts": [part]}, ("How many reservations were stranded?",), evidence)
    assert caught.value.code == "answer_plan_invalid_anchor_value_not_standalone"


def test_thousands_separator_does_not_break_anchor_match():
    evidence = [dict(citation_id="cit_1", title="Timeouts",
                     excerpt="The suite timeout is 1500 seconds.")]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote="The suite timeout is 1500 seconds.", anchor="1,500")
    plan = _parse_plan({"parts": [part]}, ("What is the suite timeout?",), evidence)
    assert plan is not None and plan.required_identifiers == ("1500",)


def test_quantity_anchor_accepts_a_value_with_unit():
    question = "How often does the stale PENDING sweeper run?"
    excerpt = (
        "Runs an internal periodic cleanup loop every 60 seconds to expire stale "
        "PENDING reservations whose TTL has elapsed."
    )
    evidence = [dict(citation_id="cit_1", title="Inventory Worker Service", excerpt=excerpt)]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=excerpt, anchor="60 seconds")
    plan = _parse_plan({"parts": [part]}, (question,), evidence)
    assert plan is not None and plan.required_identifiers == ("60",)


@pytest.mark.parametrize("anchor", ["13, ab", "13, !", "13, 7"])
def test_split_anchor_checks_each_value(anchor):
    excerpt = "13 gates with ab, ! and 17 checks"
    evidence = [dict(citation_id="cit_1", title="Gates", excerpt=excerpt)]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1", quote=excerpt, anchor=anchor)
    with pytest.raises(AnswerPlanInvalid):
        _parse_plan({"parts": [part]}, ("How many gates?",), evidence)


QUESTION = "How many reservations were stranded, and which CI job prevented recurrence?"


def _plan_response(parts):
    return httpx.Response(200, json={"response": json.dumps({"parts": parts})})


MISSING_CI_PART = {
    "index": 2, "relation": "missing", "supported": False,
    "citation_id": "", "quote": "", "anchor": "",
}


@pytest.mark.asyncio
async def test_bounded_appeal_repairs_one_missing_part_without_loosening_guards(legacy_v3):
    first = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        MISSING_CI_PART,
    ]}
    appeal = {"parts": [
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_2",
         "quote": "The reservation-replay CI job prevents recurrence.", "anchor": "reservation-replay"},
    ]}
    prompts = []

    def handle(request):
        prompts.append(json.loads(request.content)["prompt"])
        return _plan_response(appeal["parts"] if '"part_index"' in prompts[-1] else first["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        plan = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert isinstance(plan, AnswerPlan)
    assert plan.citation_ids == ("cit_1", "cit_2")
    assert plan.anchors == ("42,000", "reservation-replay")
    assert len(prompts) == 2


@pytest.mark.asyncio
async def test_bounded_appeal_rejection_keeps_the_original_abstention(legacy_v3):
    first = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        MISSING_CI_PART,
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        return _plan_response(first["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == 2


@pytest.mark.asyncio
async def test_two_missing_parts_do_not_trigger_an_appeal(legacy_v3):
    decision = {"parts": [
        {"index": 1, "relation": "missing", "supported": False,
         "citation_id": "", "quote": "", "anchor": ""},
        MISSING_CI_PART,
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        return _plan_response(decision["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == 1


@pytest.mark.asyncio
async def test_single_part_refusal_does_not_trigger_an_appeal(legacy_v3):
    evidence = [{"citation_id": "cit_1", "title": "Inventory lag", "excerpt": "About 42,000 reservations were stranded."}]
    decision = {"parts": [
        {"index": 1, "relation": "missing", "supported": False,
         "citation_id": "", "quote": "", "anchor": ""},
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        return _plan_response(decision["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency("How many reservations were stranded?", evidence, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == 1


@pytest.mark.asyncio
async def test_invalid_appeal_response_falls_back_to_the_original_abstention(legacy_v3):
    first = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        MISSING_CI_PART,
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if '"part_index"' in json.loads(request.content)["prompt"]:
            return httpx.Response(200, json={"response": json.dumps({"parts": []})})
        return _plan_response(first["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == 2


@pytest.mark.asyncio
async def test_appeal_claim_still_runs_the_anchor_guard(legacy_v3):
    first = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        MISSING_CI_PART,
    ]}
    appeal = {"parts": [
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_2",
         "quote": "The reservation-replay CI job prevents recurrence.", "anchor": "different fact"},
    ]}

    def handle(request):
        prompt = json.loads(request.content)["prompt"]
        return _plan_response(appeal["parts"] if '"part_index"' in prompt else first["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.ANCHOR


@pytest.mark.asyncio
async def test_appeal_can_be_disabled_for_a_same_code_baseline(monkeypatch):
    first = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        MISSING_CI_PART,
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        return _plan_response(first["parts"])

    monkeypatch.setattr(
        "src.retrieval.answer_plan.get_settings",
        lambda: SimpleNamespace(OLLAMA_LLM_MODEL="qwen3:4b", ANSWER_PLAN_APPEAL_ENABLED=False,
                                ANSWER_PLAN_V4_ENABLED=False),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert result is PlanAbstention.MODEL
    assert calls == 1


@pytest.mark.asyncio
async def test_direct_plan_makes_no_appeal_call(legacy_v3):
    decision = {"parts": [
        {"index": 1, "relation": "direct", "supported": True, "citation_id": "cit_1",
         "quote": "About 42,000 reservations were stranded.", "anchor": "42,000"},
        {"index": 2, "relation": "direct", "supported": True, "citation_id": "cit_2",
         "quote": "The reservation-replay CI job prevents recurrence.", "anchor": "reservation-replay"},
    ]}
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        return _plan_response(decision["parts"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://test") as client:
        result = await plan_answer_sufficiency(QUESTION, EVIDENCE, http_client=client)

    assert isinstance(result, AnswerPlan)
    assert calls == 1


def test_pool_size_at_sentence_end_satisfies_plan():
    plan = AnswerPlan((
        PlanPart(1, "cit_1", "6 workers per pod", "6"),
        PlanPart(2, "cit_1", "pool_size=20", "20"),
    ))
    assert not missing_answer_parts(
        "Runs 6 workers per pod. [cit_1] The per-pod pool_size stayed at 20. [cit_1]", plan,
    )
    assert missing_answer_parts("Runs 6 workers per pod with pool_size=120. [cit_1]", plan)


@pytest.mark.parametrize(("anchor", "excerpt"), [
    ("1.0", "The ratio is 1.0%."), ("120%", "The ratio is 1120%."),
    ("-20", "The value is -201."), ("v4.2.0", "Release v4.2.0-rc1"),
    ("0.5%", "The ratio is 10.5%."), ("2000", "The year was 2000."),
])
def test_anchor_value_must_not_be_part_of_another_identifier(anchor, excerpt):
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=excerpt, anchor=anchor)
    with pytest.raises(AnswerPlanInvalid):
        _parse_plan({"parts": [part]}, ("What value?",), [
            dict(citation_id="cit_1", title="Value", excerpt=excerpt),
        ])


def test_inline_code_markup_does_not_change_anchor_identity():
    excerpt = "Did not include a `SET lock_timeout` guard in the migration."
    item = dict(citation_id="cit_1", title="Migration", excerpt=excerpt)
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=excerpt, anchor="SET lock_timeout guard")
    plan = _parse_plan({"parts": [part]}, ("Which migration guard was omitted?",), [item])
    assert plan.anchors == ("SET lock_timeout guard",)
    for wrong in ("SET statement_timeout guard", "SET lock_timeout always", "SET locktimeout guard"):
        with pytest.raises(AnswerPlanInvalid):
            _parse_plan({"parts": [{**part, "anchor": wrong}]}, ("Which migration guard?",), [item])


def test_subject_expansion_must_preserve_exact_predicate_and_same_service():
    excerpt = "`mail-worker` is an async service. It reads from topic `mail.events.v1`."
    item = dict(citation_id="cit_1", title="Mail", excerpt=excerpt)
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=excerpt, anchor="`mail-worker` reads from topic `mail.events.v1`")
    question = ("Which topic does mail-worker read from?",)
    plan = _parse_plan({"parts": [part]}, question, [item])
    assert plan.anchors == ("reads from topic `mail.events.v1`",)
    for wrong in ("other-worker reads from topic mail.events.v1", "mail-worker writes to topic mail.events.v1",
                  "mail-worker reads from topic mail.events.v2", "mail-worker reads from topic mail.events"):
        with pytest.raises(AnswerPlanInvalid):
            _parse_plan({"parts": [{**part, "anchor": wrong}]}, question, [item])
    with pytest.raises(AnswerPlanInvalid):
        _parse_plan({"parts": [part]}, question, [{**item, "excerpt": excerpt.replace("It reads", "It never reads")}])


def test_coordinated_setting_changes_require_two_parts():
    from src.retrieval.answer_plan import question_parts

    assert question_parts("In sync v1.2.3, how did the window and max_rows change?") == (
        "In sync v1.2.3, how did the window change?", "How did max_rows change?",
    )
    assert len(question_parts("How did research and development change?")) == 1


@pytest.mark.parametrize(("field", "quote", "values"), [
    ("window", "Expanded the window from 7 days to 30 days", "7 days to 30 days"),
    ("max_rows", "Raised `max_rows` from `250000` to `1000000`", "250000 to 1000000"),
])
def test_setting_change_paraphrase_requires_exact_field_and_ordered_values(field, quote, values):
    question = (f"How did the {field} change?",)
    evidence = [dict(citation_id="cit_1", title="Changes", excerpt=quote + ".")]
    part = dict(index=1, relation="direct", supported=True, citation_id="cit_1",
                quote=quote, anchor=f"{field} changed from {values}")
    plan = _parse_plan({"parts": [part]}, question, evidence)
    assert plan.anchors == (f"{field} from {values}",)
    for bad in (f"{field} changed from " + " to ".join(reversed(values.split(" to "))),
                f"other_field changed from {values}", f"{field} changed from {values}0"):
        with pytest.raises(AnswerPlanInvalid):
            _parse_plan({"parts": [{**part, "anchor": bad}]}, question, evidence)
    for prefix in ("Never ", "Planned to ", "Did not "):
        with pytest.raises(AnswerPlanInvalid):
            _parse_plan({"parts": [part]}, question, [{**evidence[0], "excerpt": prefix + quote}])
