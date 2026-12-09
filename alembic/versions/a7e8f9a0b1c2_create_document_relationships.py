"""create provenance-bound document relationships

Revision ID: a7e8f9a0b1c2
Revises: c6d4e2f1a8b3
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7e8f9a0b1c2"
down_revision: Union[str, Sequence[str], None] = "c6d4e2f1a8b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document_relationships",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("derived_set_id", sa.UUID(), nullable=False),
        sa.Column("relationship_key", sa.Text(), nullable=False),
        sa.Column("source_document_pk", sa.UUID(), nullable=False),
        sa.Column("source_document_version_id", sa.UUID(), nullable=False),
        sa.Column("target_document_pk", sa.UUID(), nullable=False),
        sa.Column("resolved_target_version_id", sa.UUID(), nullable=False),
        sa.Column("source_field", sa.Text(), nullable=False),
        sa.Column("relationship_type", sa.Text(), nullable=False),
        sa.Column("reference_index", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("btrim(relationship_key) <> ''", name="relationship_key_not_blank"),
        sa.CheckConstraint("btrim(source_field) <> ''", name="source_field_not_blank"),
        sa.CheckConstraint("reference_index >= 0", name="reference_index_non_negative"),
        sa.CheckConstraint("source_document_pk <> target_document_pk", name="source_target_different"),
        sa.CheckConstraint("relationship_type IN ('depends_on', 'deploys', 'affects', 'analyzes', 'involves', 'applies_to', 'monitors')", name="relationship_type_allowed"),
        sa.ForeignKeyConstraint(["organization_id", "derived_set_id"], ["derived_sets.organization_id", "derived_sets.id"], name="fk_document_relationships_derived_set", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "source_document_pk", "source_document_version_id"], ["document_versions.organization_id", "document_versions.document_pk", "document_versions.id"], name="fk_document_relationships_source_version", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "target_document_pk"], ["documents.organization_id", "documents.id"], name="fk_document_relationships_target_document", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "target_document_pk", "resolved_target_version_id"], ["document_versions.organization_id", "document_versions.document_pk", "document_versions.id"], name="fk_document_relationships_target_version", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_relationships")),
        sa.UniqueConstraint("organization_id", "derived_set_id", "relationship_key", name=op.f("uq_document_relationships_organization_id_derived_set_id_relationship_key")),
        sa.UniqueConstraint("organization_id", "derived_set_id", "source_field", "target_document_pk", name=op.f("uq_document_relationships_organization_id_derived_set_id_source_field_target_document_pk")),
    )
    for name, columns in (
        ("ix_document_relationships_source", ["organization_id", "source_document_pk"]),
        ("ix_document_relationships_target", ["organization_id", "target_document_pk"]),
        ("ix_document_relationships_type_source", ["organization_id", "relationship_type", "source_document_pk"]),
        ("ix_document_relationships_derived_set", ["organization_id", "derived_set_id"]),
    ):
        op.create_index(name, "document_relationships", columns)
    op.execute("ALTER TABLE public.document_relationships ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.document_relationships FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY document_relationships_acl_select ON public.document_relationships
        FOR SELECT TO opsbrain_app
        USING (
          organization_id = NULLIF(current_setting('app.organization_id', true), '')::uuid
          AND public.app_can_read_document_version(source_document_pk, source_document_version_id)
          AND EXISTS (
            SELECT 1 FROM public.documents AS target
            WHERE target.organization_id = document_relationships.organization_id
              AND target.id = document_relationships.target_document_pk
              AND target.current_version_id IS NOT NULL
              AND public.app_can_read_document_version(target.id, target.current_version_id)
          )
        )
    """)
    op.execute("CREATE POLICY document_relationships_no_app_write ON public.document_relationships FOR ALL TO opsbrain_app USING (false) WITH CHECK (false)")
    op.execute("""
        CREATE FUNCTION enforce_document_relationship_immutability() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'document_relationships are immutable'; END; $$
    """)
    op.execute("""
        CREATE FUNCTION enforce_document_relationship_provenance() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM derived_sets ds
            WHERE ds.organization_id = NEW.organization_id AND ds.id = NEW.derived_set_id
              AND ds.document_pk = NEW.source_document_pk
              AND ds.document_version_id = NEW.source_document_version_id
          ) THEN RAISE EXCEPTION 'relationship source must match derived set'; END IF;
          RETURN NEW;
        END; $$
    """)
    op.execute("CREATE TRIGGER document_relationships_provenance BEFORE INSERT ON document_relationships FOR EACH ROW EXECUTE FUNCTION enforce_document_relationship_provenance()")
    op.execute("CREATE TRIGGER document_relationships_immutable BEFORE UPDATE OR DELETE ON document_relationships FOR EACH ROW EXECUTE FUNCTION enforce_document_relationship_immutability()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS document_relationships_immutable ON document_relationships")
    op.execute("DROP TRIGGER IF EXISTS document_relationships_provenance ON document_relationships")
    op.execute("DROP FUNCTION IF EXISTS enforce_document_relationship_immutability()")
    op.execute("DROP FUNCTION IF EXISTS enforce_document_relationship_provenance()")
    op.execute("DROP TABLE document_relationships")
