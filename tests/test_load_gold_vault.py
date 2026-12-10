"""Regression coverage for seeding the M8 corpus more than once."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts import load_gold_vault as loader
from src.ingestion.canonicalization import canonical_content_hash
from src.ingestion.frontmatter import validate_markdown_document


@pytest.mark.asyncio
async def test_unchanged_approved_note_is_not_ingested_again(
    monkeypatch, tmp_path: Path,
) -> None:
    vault = tmp_path / "gold-vault"
    note = vault / "order-api.md"
    note.parent.mkdir()
    note.write_text(
        Path("data/gold-vault/order-api/services/order-api.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    source_uri = "obsidian://gold-vault/order-api.md"
    parsed = validate_markdown_document(note.read_text(encoding="utf-8"), source_uri=source_uri)
    approved = parsed.model_copy(update={
        "frontmatter": parsed.frontmatter.model_copy(update={"review_state": "approved"})
    })
    current = SimpleNamespace(
        content_hash=canonical_content_hash(approved),
        review_state="approved",
        record_state="active",
        current_source_uri=source_uri,
    )

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def scalar(self, _query):
            return current.content_hash

        async def commit(self):
            return None

    async def unexpected(*_args, **_kwargs):
        pytest.fail("unchanged approved note was ingested or reviewed again")

    monkeypatch.setattr(loader, "VAULT_ROOTS", (("gold-vault", vault),))
    monkeypatch.setattr(loader, "WorkerAsyncSessionLocal", Session)
    monkeypatch.setattr(loader, "ingest_validated_document", unexpected)
    monkeypatch.setattr(loader, "submit_review_decision", unexpected)

    assert await loader._seed_documents(seeded={"organization_id": object(), "author_id": object()}) == (1, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "different_value"),
    [
        ("chunking_version", "legacy-chunker"),
        ("configuration_payload", {"max_characters": 400}),
        ("configuration_hash", "wrong-hash"),
        ("status", "inactive"),
    ],
)
async def test_existing_gold_configuration_must_match_frozen_profile(
    field: str, different_value: object,
) -> None:
    payload = {"max_characters": 1200}
    configuration = SimpleNamespace(
        chunking_version=loader.CHUNKING_VERSION,
        embedding_model="nomic-embed-text",
        embedding_dimensions=768,
        full_text_configuration="english",
        relationship_extractor_version="frontmatter-v1",
        configuration_payload=payload,
        configuration_hash=loader.sha256(repr(sorted(payload.items())).encode()).hexdigest(),
        status="active",
    )
    class Session:
        async def scalar(self, _query):
            return configuration

    args = {
        "organization_id": uuid4(),
        "principal_id": uuid4(),
        "dimensions": 768,
        "full_text_configuration": "english",
        "relationship_extractor_version": "frontmatter-v1",
    }
    assert await loader._configuration(Session(), **args) is configuration

    setattr(configuration, field, different_value)
    with pytest.raises(ValueError, match="gold-eval configuration conflicts"):
        await loader._configuration(Session(), **args)
