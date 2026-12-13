import json

import httpx
import pytest

from src.retrieval import generation
from src.retrieval.answer_plan import PlanPart
from src.retrieval.generation import (
    GenerationInvalid,
    GenerationUnavailable,
    generate_answer,
    validate_generated_payload,
)


def _evidence():
    return [
        {
            "citation_id": "cit_1",
            "title": "Fraud Service",
            "excerpt": "Fraud Service rejects transactions when FRAUD_TIMEOUT_MS is exceeded.",
            "document_id": "fraud-service",
            "source_uri": "file:///private/vault/fraud.md",
            "scores": {"vector": 0.9},
        },
        {
            "citation_id": "cit_2",
            "title": "Payment Service",
            "excerpt": "Payment Service captures authorizations asynchronously.",
            "document_id": "payment-service",
            "source_uri": "file:///private/vault/payment.md",
            "scores": {"vector": 0.8},
        },
    ]


def test_validate_renders_sentence_level_citations_and_deduplicates_answer_citations():
    payload = {
        "sentences": [
            {
                "text": "Fraud Service rejects transactions that exceed FRAUD_TIMEOUT_MS.",
                "citation_ids": ["cit_1"],
            },
            {
                "text": "Payment Service captures authorizations asynchronously.",
                "citation_ids": ["cit_2", "cit_1"],
            },
        ]
    }

    answer, citations = validate_generated_payload(
        "How do Fraud Service and Payment Service behave?",
        payload,
        _evidence(),
    )

    assert answer == (
        "Fraud Service rejects transactions that exceed FRAUD_TIMEOUT_MS. [cit_1] "
        "Payment Service captures authorizations asynchronously. [cit_2][cit_1]"
    )
    assert citations == ("cit_1", "cit_2")


@pytest.mark.parametrize(
    "sentences, expected_code",
    [
        ([], "sentences_missing"),
        ([{"text": "Known.", "citation_ids": []}], "sentence_1_citations_missing"),
        (
            [{"text": "Unknown.", "citation_ids": ["cit_9"]}],
            "sentence_1_citation_id_unknown",
        ),
        (
            [{"text": "Repeated.", "citation_ids": ["cit_1", "cit_1"]}],
            "sentence_1_citation_id_duplicate",
        ),
        (
            [{"text": "Marker [cit_1] inside text.", "citation_ids": ["cit_1"]}],
            "sentence_1_text_contains_marker",
        ),
        (
            [
                {
                    "text": "Fraud Service uses MISSING_FLAG.",
                    "citation_ids": ["cit_1"],
                }
            ],
            "sentence_1_identifier_not_supported_by_citation",
        ),
        (
            [{"text": "Uncited.", "citation_ids": ["cit_not.valid"]}],
            "sentence_1_citation_id_malformed",
        ),
    ],
)
def test_validate_rejects_citation_contract_violations(sentences, expected_code):
    with pytest.raises(GenerationInvalid) as error:
        validate_generated_payload("Question?", {"sentences": sentences}, _evidence())

    assert str(error.value) == expected_code


def test_validate_allows_identifier_present_in_the_question():
    payload = {
        "sentences": [
            {
                "text": "The limit is documented as FRAUD_TIMEOUT_MS.",
                "citation_ids": ["cit_1"],
            }
        ]
    }

    answer, citations = validate_generated_payload(
        "What is FRAUD_TIMEOUT_MS?", payload, _evidence(),
    )

    assert "FRAUD_TIMEOUT_MS" in answer
    assert citations == ("cit_1",)


@pytest.mark.asyncio
async def test_generation_keeps_each_part_bound_to_its_evidence():
    evidence = _evidence()
    evidence[0]["excerpt"] = "142 orders were affected."
    evidence[1]["excerpt"] = "The handler skipped rowcount == 0 and rollback."
    parts = (
        PlanPart(1, "cit_1", evidence[0]["excerpt"], "142"),
        PlanPart(2, "cit_2", evidence[1]["excerpt"], "rowcount == 0", ("rollback",)),
    )

    def handle(request):
        prompt = json.loads(request.content)["prompt"]
        data = next(json.loads(line) for line in prompt.splitlines() if line.startswith("{"))
        assert data["answer_parts"] == [
            {"index": 1, "citation_id": "cit_1", "anchors": ["142"]},
            {"index": 2, "citation_id": "cit_2", "anchors": ["rowcount == 0", "rollback"]},
        ]
        sentences = [
            {"text": "142 orders were affected.", "citation_ids": ["cit_1"]},
            {"text": "The handler skipped rowcount == 0 and rollback.", "citation_ids": ["cit_2"]},
        ]
        return httpx.Response(200, json={"response": json.dumps({"sentences": sentences})})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        result = await generate_answer(
            "How many orders, and which checks were skipped?", evidence,
            plan_parts=parts, http_client=client,
        )
    assert result.prompt_version == "v2"
    assert result.citations == ("cit_1", "cit_2")


@pytest.mark.asyncio
async def test_generation_rejects_a_plan_outside_authorized_evidence_before_sending():
    def unexpected_request(request):
        pytest.fail("A plan with an unknown citation reached Ollama")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(unexpected_request), base_url="http://test"
    ) as client:
        with pytest.raises(GenerationInvalid, match="plan_citation_unknown"):
            await generate_answer(
                "Which limit?", _evidence(),
                plan_parts=(PlanPart(1, "cit_3", "Other limit", "Other limit"),),
                http_client=client,
            )


@pytest.mark.asyncio
async def test_generate_answer_sends_only_authorized_fields_and_uses_configured_options(monkeypatch):
    requests = []

    def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return httpx.Response(
            200,
            json={
                "model": "reported-model",
                "response": json.dumps(
                    {
                        "sentences": [
                            {
                                "text": "Fraud Service rejects transactions when FRAUD_TIMEOUT_MS is exceeded.",
                                "citation_ids": ["cit_1"],
                            }
                        ]
                    }
                ),
            },
        )

    monkeypatch.setattr(
        generation,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "OLLAMA_LLM_MODEL": "configured-model",
                "OLLAMA_GENERATION_TIMEOUT_SECONDS": 12.5,
                "OLLAMA_GENERATION_NUM_PREDICT": 321,
            },
        )(),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        result = await generate_answer(
            "What does Fraud Service do?", _evidence(),
            plan_parts=(PlanPart(1, "cit_1", "FRAUD_TIMEOUT_MS", "FRAUD_TIMEOUT_MS"),),
            http_client=client,
        )

    assert result.answer.endswith("[cit_1]")
    assert result.citations == ("cit_1",)
    assert result.model == "reported-model"
    assert len(requests) == 1
    payload = requests[0]
    assert payload["model"] == "configured-model"
    assert payload["stream"] is False
    assert payload["think"] is False
    assert payload["options"] == {"temperature": 0, "num_predict": 321}
    assert payload["format"]["required"] == ["sentences"]
    sentence_schema = payload["format"]["properties"]["sentences"]["items"]
    assert sentence_schema["properties"]["citation_ids"]["items"]["enum"] == ["cit_1", "cit_2"]
    prompt = payload["prompt"]
    assert "cit_1" in prompt
    assert "FRAUD_TIMEOUT_MS" in prompt
    assert "Fraud Service rejects transactions" in prompt
    assert "fraud-service" not in prompt
    assert "file:///private/vault/fraud.md" not in prompt
    assert "payment-service" not in prompt


@pytest.mark.asyncio
async def test_generate_answer_treats_http_and_json_failures_as_unavailable(monkeypatch):
    monkeypatch.setattr(
        generation,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "OLLAMA_LLM_MODEL": "configured-model",
                "OLLAMA_GENERATION_TIMEOUT_SECONDS": 1.0,
                "OLLAMA_GENERATION_NUM_PREDICT": 10,
            },
        )(),
    )

    def failing(request):
        return httpx.Response(500, json={"error": "boom"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(failing), base_url="http://test"
    ) as client:
        with pytest.raises(GenerationUnavailable):
            await generate_answer("Question?", _evidence(), http_client=client)

    def not_json(request):
        return httpx.Response(200, json={"model": "m", "response": "not-json"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(not_json), base_url="http://test"
    ) as client:
        with pytest.raises(GenerationUnavailable):
            await generate_answer("Question?", _evidence(), http_client=client)


@pytest.mark.asyncio
async def test_generate_answer_rejects_invalid_model_output(monkeypatch):
    monkeypatch.setattr(
        generation,
        "get_settings",
        lambda: type(
            "Settings",
            (),
            {
                "OLLAMA_LLM_MODEL": "configured-model",
                "OLLAMA_GENERATION_TIMEOUT_SECONDS": 1.0,
                "OLLAMA_GENERATION_NUM_PREDICT": 10,
            },
        )(),
    )

    def handle(request):
        return httpx.Response(
            200,
            json={
                "model": "m",
                "response": json.dumps(
                    {"sentences": [{"text": "x", "citation_ids": ["cit_missing"]}]}
                ),
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="http://test"
    ) as client:
        with pytest.raises(GenerationInvalid):
            await generate_answer("Question?", _evidence(), http_client=client)


def test_validate_rejects_malformed_authorized_evidence():
    evidence = [{"citation_id": "cit_1", "title": "t"}]

    with pytest.raises(ValueError):
        validate_generated_payload(
            "Question?", {"sentences": []}, evidence,
        )


def _evidence_with_excerpt(excerpt: str):
    return [{
        "citation_id": "cit_1",
        "title": "Evidence",
        "excerpt": excerpt,
    }]


def test_validate_requires_exact_identifier_token_not_substring():
    evidence = _evidence_with_excerpt("The order_api_v2 endpoint is enabled.")

    with pytest.raises(GenerationInvalid) as error:
        validate_generated_payload(
            "Which endpoint is enabled?",
            {"sentences": [{
                "text": "The order_api endpoint is enabled.",
                "citation_ids": ["cit_1"],
            }]},
            evidence,
        )

    assert str(error.value) == "sentence_1_identifier_not_supported_by_citation"


def test_validate_rejects_shortened_version_from_question_and_excerpt():
    evidence = _evidence_with_excerpt("TaxBreakdownQuery in v4.2.0 saturated the DB pool.")
    answer, _ = validate_generated_payload(
        "Which query in v4.2.0 saturated the DB pool?",
        {"sentences": [{"text": "TaxBreakdownQuery in v4.2.0 saturated the DB pool.", "citation_ids": ["cit_1"]}]},
        evidence,
    )
    assert "v4.2.0" in answer
    with pytest.raises(GenerationInvalid) as error:
        validate_generated_payload(
            "Which query in v4.2.0 saturated the DB pool?",
            {"sentences": [{"text": "TaxBreakdownQuery in v4 saturated the DB pool.", "citation_ids": ["cit_1"]}]},
            evidence,
        )
    assert str(error.value) == "sentence_1_identifier_not_supported_by_citation"


def test_validate_rejects_unsupported_single_digit_count():
    evidence = _evidence_with_excerpt(
        "The inventory-worker-prod group consumes partitioned reservation commands."
    )
    with pytest.raises(GenerationInvalid) as error:
        validate_generated_payload(
            "How many Kafka partitions feed inventory-worker-prod?",
            {"sentences": [{
                "text": "inventory-worker-prod uses 1 partition.",
                "citation_ids": ["cit_1"],
            }]},
            evidence,
        )
    assert str(error.value) == "sentence_1_identifier_not_supported_by_citation"


def test_validate_does_not_treat_iso_dates_as_identifiers():
    evidence = _evidence_with_excerpt(
        "On November 27, 2026 at 03:00+07:00 the sweeper fell behind."
    )

    answer, _ = validate_generated_payload(
        "When did the sweeper fall behind?",
        {"sentences": [{
            "text": "The sweeper fell behind on 2026-11-27.",
            "citation_ids": ["cit_1"],
        }]},
        evidence,
    )
    assert "2026-11-27" in answer


def test_validate_does_not_treat_calendar_years_as_identifiers():
    evidence = _evidence_with_excerpt(
        "On November 27, 2025 the sweeper fell behind."
    )

    answer, _ = validate_generated_payload(
        "When did the sweeper fall behind?",
        {"sentences": [{
            "text": "The sweeper fell behind on November 27, 2026.",
            "citation_ids": ["cit_1"],
        }]},
        evidence,
    )
    assert "2026" in answer


def test_validate_checks_hyphenated_uppercase_identifiers():
    evidence = _evidence_with_excerpt("The pod was terminated with OOM-137.")

    answer, _ = validate_generated_payload(
        "Why was the pod terminated?",
        {"sentences": [{
            "text": "The pod was terminated with OOM-137.",
            "citation_ids": ["cit_1"],
        }]},
        evidence,
    )
    assert "OOM-137" in answer

    with pytest.raises(GenerationInvalid):
        validate_generated_payload(
            "Why was the pod terminated?",
            {"sentences": [{
                "text": "The pod was terminated with OOM-138.",
                "citation_ids": ["cit_1"],
            }]},
            evidence,
        )


def test_validate_checks_standalone_numbers_and_percentages():
    evidence = _evidence_with_excerpt("HTTP 504 rose to 75% of requests.")

    _, _ = validate_generated_payload(
        "What happened?",
        {"sentences": [{
            "text": "HTTP 504 rose to 75% of requests.",
            "citation_ids": ["cit_1"],
        }]},
        evidence,
    )

    with pytest.raises(GenerationInvalid):
        validate_generated_payload(
            "What happened?",
            {"sentences": [{
                "text": "HTTP 505 rose to 75% of requests.",
                "citation_ids": ["cit_1"],
            }]},
            evidence,
        )


def test_validate_normalizes_thousands_separators():
    evidence = _evidence_with_excerpt("About 42,000 reservations were stranded.")

    answer, _ = validate_generated_payload(
        "How many reservations were stranded?",
        {"sentences": [{
            "text": "About 42000 reservations were stranded.",
            "citation_ids": ["cit_1"],
        }]},
        evidence,
    )
    assert "42000" in answer


@pytest.mark.parametrize(("value", "tokens"), [
    ("pool_size=20.", {"pool_size", "20"}),
    ("v4.2.0-rc1.", {"v4.2.0-rc1"}),
    ("-20 and +20.", {"-20", "+20"}),
    ("1.0% and 120%.", {"1.0%", "120%"}),
    ("1,500 and 2,000.", {"1500", "2000"}),
    ("2026-11-27 03:00+07:00", set()),
    ("1500-second timeout", {"1500"}),
])
def test_numeric_identifier_boundaries(value, tokens):
    from src.retrieval.generation import _identifier_tokens
    assert _identifier_tokens(value) == tokens


@pytest.mark.parametrize(("src", "claim"), [
    ("20", "-20"), ("-20", "20"), ("1.0%", "1.0"), ("120%", "120"),
    ("v4.2.0-rc1", "v4.2.0-rc2"), ("2001", "2,000"), ("120", "20"),
])
def test_numeric_claim_changes_are_rejected(src, claim):
    with pytest.raises(GenerationInvalid):
        validate_generated_payload(
            "What value?",
            {"sentences": [{"text": f"Value is {claim}.", "citation_ids": ["cit_1"]}]},
            _evidence_with_excerpt(f"Value is {src}."),
        )
