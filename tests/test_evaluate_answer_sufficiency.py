import pytest

from scripts import evaluate_answer_sufficiency as evaluation


@pytest.mark.asyncio
async def test_offline_sufficiency_evaluation_separates_answerability_from_retrieval(monkeypatch):
    async def verifier(question, evidence):
        return question == "supported" and bool(evidence)

    monkeypatch.setattr(evaluation, "check_answer_sufficiency", verifier)
    raw = {
        "dataset_version": "test-v1",
        "strategy": "hybrid_graph",
        "response_mode": "evidence_only",
        "top_k": 5,
        "cases": [
            {"id": "A", "response": {"evidence": [{"excerpt": "fact"}]}},
            {"id": "B", "response": {"evidence": [{"excerpt": "irrelevant"}]}},
        ],
    }
    gold = {
        "A": {"question": "supported", "answerable": True},
        "B": {"question": "unsupported", "answerable": False},
    }

    result = await evaluation.evaluate(raw, gold)

    assert result["metrics"] == {
        "case_count": 2,
        "scored_count": 2,
        "unavailable_count": 0,
        "answerable_pass": 1,
        "answerable_abstain": 0,
        "unanswerable_pass": 0,
        "unanswerable_abstain": 1,
    }
    assert [case["sufficient"] for case in result["cases"]] == [True, False]


def test_cli_holdout_mode_uses_provided_evidence_and_records_hash(
    monkeypatch, tmp_path, capsys,
):
    import hashlib
    import json
    import sys

    seen = []

    async def verifier(question, evidence):
        seen.append((question, [item["citation_id"] for item in evidence]))
        return question == "supported"

    monkeypatch.setattr(evaluation, "check_answer_sufficiency", verifier)
    holdout = tmp_path / "holdout.jsonl"
    holdout.write_text(
        "\n".join(json.dumps(case) for case in (
            {
                "id": "H-1", "question": "supported", "answerable": True,
                "evidence": [{"citation_id": "cit_1", "title": "T", "excerpt": "fact"}],
            },
            {
                "id": "H-2", "question": "unsupported", "answerable": False,
                "evidence": [
                    {"citation_id": "cit_1", "title": "T", "excerpt": "a"},
                    {"citation_id": "cit_2", "title": "T", "excerpt": "b"},
                ],
            },
        )) + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "result.json"
    monkeypatch.setattr(sys, "argv", [
        "evaluate_answer_sufficiency", "--holdout", str(holdout), "--output", str(output),
    ])

    evaluation.main()

    result = json.loads(output.read_text(encoding="utf-8"))
    assert seen == [("supported", ["cit_1"]), ("unsupported", ["cit_1", "cit_2"])]
    assert result["dataset_version"] == "holdout"
    assert result["source_strategy"] == "provided_evidence"
    assert result["source_top_k"] == 2
    assert result["holdout_sha256"] == hashlib.sha256(holdout.read_bytes()).hexdigest()
    assert "source_run_sha256" not in result and "gold_sha256" not in result
    assert result["metrics"]["answerable_pass"] == 1
    assert result["metrics"]["unanswerable_abstain"] == 1
    # Output stores decisions only, never question text or excerpts.
    assert "fact" not in output.read_text(encoding="utf-8")
    assert json.loads(capsys.readouterr().out) == result["metrics"]


def test_cli_rejects_holdout_combined_with_raw_run(monkeypatch, tmp_path):
    import sys

    import pytest as _pytest

    monkeypatch.setattr(sys, "argv", [
        "evaluate_answer_sufficiency",
        "--holdout", str(tmp_path / "h.jsonl"),
        "--raw-run", str(tmp_path / "r.json"),
        "--output", str(tmp_path / "o.json"),
    ])
    with _pytest.raises(SystemExit) as exc:
        evaluation.main()
    assert exc.value.code == 2
    assert not (tmp_path / "o.json").exists()
