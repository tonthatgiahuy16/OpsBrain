import argparse
import json

import httpx
import pytest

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


def test_partial_source_coverage_does_not_count_as_complete():
    result = evaluation._evaluate_case(
        _case(source_document_ids=["public-doc", "second-doc"]),
        split="development", http_status=200, response=_response(),
        error_code=None, request_error=None,
    )
    assert evaluation._summarize([result])["answered_with_expected_citation_rate"] == 0.0


def test_revoked_sources_are_checked_alongside_excluded_and_forbidden():
    result = evaluation._evaluate_case(
        _case(excluded_document_ids=["old-doc"], revoked_document_ids=["public-doc"]),
        split="development", http_status=200, response=_response(),
        error_code=None, request_error=None,
    )
    assert result["acl_leak"] is True
    assert result["forbidden_documents_disclosed"] == ["public-doc"]
    assert result["forbidden_document_ids"] == ["old-doc", "public-doc", "secret-doc"]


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


def test_evaluate_case_attributes_abstention_from_audit():
    result = evaluation._evaluate_case(
        _case(answerable=False),
        split="holdout",
        http_status=200,
        response=_response(
            status="abstained",
            abstained=True,
            answer=None,
            citations=[],
            evidence=[],
            abstention_reason="insufficient_evidence",
        ),
        error_code=None,
        request_error=None,
        request_id="req-abstain",
        audit={"plan_reason": "backend_anchor_unsupported"},
    )

    assert result["request_id"] == "req-abstain"
    assert result["plan_reason"] == "backend_anchor_unsupported"
    assert result["evidence_source"] == "answer_response"
    assert result["evidence_count"] == 0
    assert result["abstention_correct"] is True


def test_evaluate_case_uses_failure_evidence_and_audit_latency():
    result = evaluation._evaluate_case(
        _case(
            answerable=False,
            expected_document_ids=["inventory-worker"],
        ),
        split="holdout",
        http_status=502,
        response=None,
        error_code="generation_invalid",
        request_error=None,
        request_id="req-failed",
        audit={
            "error_detail": "answer_plan_invalid_anchor_missing_value",
            "latency_ms": {
                "retrieval": 5, "verifier": 40, "generation": None, "total": 45,
            },
        },
        evidence=[{"citation_id": "cit_1", "document_id": "inventory-worker"}],
    )

    assert result["request_id"] == "req-failed"
    assert result["error_detail"] == "answer_plan_invalid_anchor_missing_value"
    assert result["evidence_source"] == "evidence_only_rerun"
    assert result["evidence_document_ids"] == ["inventory-worker"]
    assert result["retrieved_expected_document_ids"] == ["inventory-worker"]
    assert result["latency_ms"]["verifier"] == 40
    assert result["latency_ms"]["total"] == 45


def test_stability_flags_a_case_that_changes_outcome_between_runs():
    answered = evaluation._evaluate_case(
        _case(id="case-A"),
        split="holdout",
        http_status=200,
        response=_response(),
        error_code=None,
        request_error=None,
        run=1,
    )
    failed = evaluation._evaluate_case(
        _case(id="case-A"),
        split="holdout",
        http_status=502,
        response=None,
        error_code="generation_invalid",
        request_error=None,
        run=2,
    )

    stability = evaluation._stability([answered, failed])

    assert stability["run_count"] == 2
    assert stability["stable_cases"] == []
    assert stability["unstable_cases"] == ["case-A"]
    assert stability["cases"]["case-A"]["outcomes"] == ["answered", "generation_invalid"]


def test_stability_distinguishes_model_refusal_from_backend_guard():
    def abstained(plan_reason):
        return evaluation._evaluate_case(
            _case(id="case-B", answerable=False),
            split="holdout",
            http_status=200,
            response=_response(
                status="abstained", abstained=True, answer=None, citations=[], evidence=[],
            ),
            error_code=None,
            request_error=None,
            audit={"plan_reason": plan_reason},
        )

    stability = evaluation._stability([
        abstained("model_unsupported"),
        abstained("backend_anchor_unsupported"),
    ])

    assert stability["unstable_cases"] == ["case-B"]
    assert stability["cases"]["case-B"]["outcomes"] == [
        "abstained:model_unsupported",
        "abstained:backend_anchor_unsupported",
    ]


def test_summarize_separates_model_and_guard_abstention():
    model = evaluation._evaluate_case(
        _case(id="case-model", answerable=False),
        split="holdout",
        http_status=200,
        response=_response(
            status="abstained", abstained=True, answer=None, citations=[], evidence=[],
        ),
        error_code=None,
        request_error=None,
        audit={"plan_reason": "model_unsupported"},
    )
    guard = evaluation._evaluate_case(
        _case(id="case-guard", answerable=False),
        split="holdout",
        http_status=200,
        response=_response(
            status="abstained", abstained=True, answer=None, citations=[], evidence=[],
        ),
        error_code=None,
        request_error=None,
        audit={"plan_reason": "backend_anchor_unsupported"},
    )

    summary = evaluation._summarize([model, guard])

    assert summary["model_abstained_count"] == 1
    assert summary["guard_abstained_count"] == 1
    assert summary["plan_reason_counts"] == {
        "model_unsupported": 1, "backend_anchor_unsupported": 1,
    }


def test_write_output_replaces_the_previous_run_file(tmp_path):
    path = tmp_path / "run.json"

    evaluation._write_output(path, {"a": 1})
    evaluation._write_output(path, {"a": 2})

    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2}
    assert not (tmp_path / "run.json.tmp").exists()


def test_request_id_prefers_the_body_then_the_header():
    body_response = httpx.Response(
        200, json={"request_id": "body-id"}, headers={"X-Request-Id": "header-id"},
    )
    header_response = httpx.Response(
        502, json={"error": {"code": "generation_invalid"}},
        headers={"X-Request-Id": "header-id"},
    )

    assert evaluation._request_id(body_response, {"request_id": "body-id"}) == "body-id"
    assert evaluation._request_id(header_response, {"error": {"code": "x"}}) == "header-id"
    assert evaluation._request_id(httpx.Response(200), None) is None


@pytest.mark.asyncio
async def test_failure_evidence_reasks_in_evidence_only_mode():
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"evidence": [
            {"citation_id": "cit_1", "document_id": "inventory-worker"},
        ]})

    args = argparse.Namespace(strategy="hybrid", top_k=5)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://test",
    ) as client:
        evidence = await evaluation._failure_evidence(
            client, {"id": "case-1", "question": "Which tables?"}, "token", args,
        )

    assert requests[0]["response_mode"] == "evidence_only"
    assert evidence == [{"citation_id": "cit_1", "document_id": "inventory-worker"}]


@pytest.mark.asyncio
async def test_failure_evidence_returns_none_for_a_failed_reask():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(503)),
        base_url="http://test",
    ) as client:
        evidence = await evaluation._failure_evidence(
            client, {"id": "case-1", "question": "Q"}, "token",
            argparse.Namespace(strategy="hybrid", top_k=5),
        )

    assert evidence is None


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
