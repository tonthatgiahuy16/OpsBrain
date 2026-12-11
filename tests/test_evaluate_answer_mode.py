from scripts import evaluate_answer_mode as evaluation


def _case(**overrides):
    case = {
        "id": "case-1",
        "category": "incident",
        "answerable": True,
        "forbidden_document_ids": ["secret-doc"],
    }
    case.update(overrides)
    return case


def _response(**overrides):
    response = {
        "status": "answered",
        "abstained": False,
        "abstention_reason": None,
        "answer": "Grounded. [cit_1]",
        "citations": ["cit_1"],
        "evidence": [
            {"citation_id": "cit_1", "document_id": "public-doc"},
        ],
        "configuration": {"generator_model": "qwen3:4b"},
        "latency_ms": {
            "retrieval": 10, "verifier": 20, "generation": 30, "total": 60,
        },
    }
    response.update(overrides)
    return response


def test_evaluate_case_flags_unknown_citation_and_acl_leak():
    result = evaluation._evaluate_case(
        _case(),
        split="m8",
        http_status=200,
        response=_response(
            answer="Leak. [cit_9]",
            citations=["cit_1", "cit_9"],
            evidence=[
                {"citation_id": "cit_1", "document_id": "public-doc"},
                {"citation_id": "cit_2", "document_id": "secret-doc"},
            ],
        ),
        error_code=None,
        request_error=None,
    )

    assert result["unknown_citation_ids"] == ["cit_9"]
    assert result["citation_hallucination"] is True
    assert result["forbidden_documents_disclosed"] == ["secret-doc"]
    assert result["acl_leak"] is True
    assert result["latency_ms"]["generation"] == 30


def test_evaluate_case_records_http_error_without_response_body():
    result = evaluation._evaluate_case(
        _case(),
        split="holdout",
        http_status=502,
        response=None,
        error_code="generation_invalid",
        request_error=None,
    )

    assert result["http_status"] == 502
    assert result["error_code"] == "generation_invalid"
    assert result["status"] is None
    assert result["citation_hallucination"] is False
    assert result["answer_present"] is False


def test_summarize_counts_errors_hallucinations_leaks_and_stage_latency():
    answered = evaluation._evaluate_case(
        _case(),
        split="m8",
        http_status=200,
        response=_response(),
        error_code=None,
        request_error=None,
    )
    failed = evaluation._evaluate_case(
        _case(id="case-2"),
        split="m8",
        http_status=503,
        response=None,
        error_code="generation_unavailable",
        request_error=None,
    )

    summary = evaluation._summarize([answered, failed])

    assert summary["case_count"] == 2
    assert summary["status_counts"] == {None: 1, "answered": 1}
    assert summary["answered_count"] == 1
    assert summary["http_error_count"] == 1
    assert summary["http_error_cases"] == ["case-2"]
    assert summary["error_code_counts"] == {"generation_unavailable": 1}
    assert summary["citation_hallucination_cases"] == []
    assert summary["acl_leak_cases"] == []
    assert summary["latency_ms"]["generation"]["count"] == 1
    assert summary["latency_ms"]["generation"]["avg"] == 30.0
