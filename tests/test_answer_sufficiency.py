import json

import httpx
import pytest

from src.retrieval.sufficiency import SufficiencyUnavailable, check_answer_sufficiency


@pytest.mark.asyncio
async def test_sufficiency_verifier_sends_only_authorized_context_and_uses_boolean_decision():
    requests = []

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(200, json={"response": '{"sufficient": false}'})

    evidence = [{
        "citation_id": "cit_1",
        "title": "Fraud Service",
        "excerpt": "The production API key for Fraud Service is unknown.",
        "document_id": "private-internal-id",
        "source_uri": "file:///private/vault/note.md",
        "scores": {"vector": 0.9},
    }]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        result = await check_answer_sufficiency(
            "What is the production API key?", evidence, http_client=client,
        )

    assert result is False
    assert len(requests) == 1
    assert requests[0]["stream"] is False
    assert requests[0]["format"]["required"] == ["sufficient"]
    assert requests[0]["think"] is False
    assert requests[0]["options"]["temperature"] == 0
    assert requests[0]["options"]["num_predict"] == 64
    assert '"question": "What is the production API key?"' in requests[0]["prompt"]
    assert '"citation_id": "cit_1"' in requests[0]["prompt"]
    assert "private-internal-id" not in requests[0]["prompt"]
    assert "file:///private/vault" not in requests[0]["prompt"]
    assert "0.9" not in requests[0]["prompt"]


@pytest.mark.asyncio
async def test_sufficiency_verifier_rejects_invalid_or_unavailable_decisions():
    evidence = [{"citation_id": "cit_1", "title": "A", "excerpt": "Fact A"}]

    for response in (
        httpx.Response(200, json={"response": '{"sufficient": "yes"}'}),
        httpx.Response(503, json={"error": "model unavailable"}),
    ):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _request: response),
            base_url="http://test",
        ) as client:
            with pytest.raises(SufficiencyUnavailable):
                await check_answer_sufficiency("What is Fact?", evidence, http_client=client)


@pytest.mark.asyncio
async def test_sufficiency_rejects_missing_explicit_identifier_before_model_call():
    def unexpected_call(_request):
        raise AssertionError("model must not see a question missing its exact identifier")

    evidence = [{
        "citation_id": "cit_1",
        "title": "Warehouse ETL Sync",
        "excerpt": "The public incident mentions spill_to_disk but no allocator ceiling.",
    }]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(unexpected_call), base_url="http://test"
    ) as client:
        result = await check_answer_sufficiency(
            "What memory.limit_in_bytes and spill_to_disk findings were in the restricted postmortem?",
            evidence,
            http_client=client,
        )
    assert result is False


@pytest.mark.asyncio
async def test_sufficiency_rejects_low_question_coverage_before_model_call():
    def unexpected_call(_request):
        raise AssertionError("model must not see weakly matching evidence")

    evidence = [{
        "citation_id": "cit_1",
        "title": "Auth Gateway",
        "excerpt": "The JWT validation alert fires on elevated error rates.",
    }]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(unexpected_call), base_url="http://test"
    ) as client:
        result = await check_answer_sufficiency(
            "Which Slack channel and PagerDuty escalation policy receive pages?",
            evidence,
            http_client=client,
        )
    assert result is False


@pytest.mark.asyncio
async def test_ordinary_hyphen_phrase_can_pass_to_verifier_without_exact_match():
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json={"response": '{"sufficient": true}'})

    evidence = [{
        "citation_id": "cit_1",
        "title": "Mart Gate Runner",
        "excerpt": "The session triage guidance requires diagnostic access and approval.",
    }]
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        result = await check_answer_sufficiency(
            "Which session-triage guidance requires diagnostic access and approval?",
            evidence,
            http_client=client,
        )
    assert result is True
    assert len(calls) == 1
