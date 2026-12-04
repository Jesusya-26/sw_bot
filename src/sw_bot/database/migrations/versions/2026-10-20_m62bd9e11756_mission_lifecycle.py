"""Publish missions, enforce participant capacity and review join requests."""

# Alembic installs operation methods on its module proxy at runtime.
# pylint: disable=no-member

import sqlalchemy as sa
from alembic import op

revision = "m62bd9e11756"
down_revision = "l51ac8d00645"
branch_labels = None
depends_on = None


def upgrade():
    """Add mission publication, participation limits, results and join request handling."""
    op.execute("ALTER TYPE workflow.mission_request_operation_enum ADD VALUE IF NOT EXISTS 'join'")
    for column in (
        sa.Column("max_participants", sa.Integer(), nullable=False, server_default=sa.text("10")),
        sa.Column("is_free", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("publication_audience", sa.String(16), nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("creation_key", sa.String(96), nullable=True),
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
    ):
        op.add_column("missions", column, schema="shinobi")
    op.execute(
        "UPDATE shinobi.missions m SET max_participants = greatest(10, (SELECT count(*) FROM shinobi.mission_participants p WHERE p.mission_id = m.mission_id))"
    )
    op.create_foreign_key(
        "missions_fk_created_by_user_id__telegram_users",
        "missions",
        "telegram_users",
        ["created_by_user_id"],
        ["user_id"],
        source_schema="shinobi",
        referent_schema="auth",
    )
    op.create_unique_constraint(
        "missions_creator_creation_key", "missions", ["created_by_user_id", "creation_key"], schema="shinobi"
    )
    for name, expression in (
        ("missions_max_participants_positive", "max_participants > 0"),
        ("missions_revision_positive", "revision > 0"),
        (
            "missions_publication_audience_valid",
            "publication_audience IS NULL OR publication_audience IN ('village', 'all')",
        ),
        (
            "missions_publication_state_valid",
            "(published_at IS NULL AND publication_audience IS NULL) OR (published_at IS NOT NULL AND publication_audience IS NOT NULL AND is_free)",
        ),
    ):
        op.create_check_constraint(name, "missions", expression, schema="shinobi")
    op.add_column(
        "mission_request_details",
        sa.Column("expected_mission_revision", sa.BigInteger(), nullable=True),
        schema="workflow",
    )
    op.execute(
        """
        CREATE FUNCTION shinobi.guard_mission_participant_capacity() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE maximum integer; occupied bigint;
        BEGIN
            IF TG_OP = 'UPDATE' AND NEW.mission_id = OLD.mission_id AND NEW.character_id = OLD.character_id THEN
                RETURN NEW;
            END IF;
            SELECT max_participants INTO maximum FROM shinobi.missions WHERE mission_id = NEW.mission_id FOR UPDATE;
            SELECT count(*) INTO occupied FROM shinobi.mission_participants WHERE mission_id = NEW.mission_id;
            IF occupied >= maximum THEN
                RAISE EXCEPTION 'mission participant capacity exceeded';
            END IF;
            RETURN NEW;
        END;
        $$;
    """
    )
    op.execute(
        "CREATE TRIGGER mission_participants_capacity BEFORE INSERT OR UPDATE ON shinobi.mission_participants "
        "FOR EACH ROW EXECUTE FUNCTION shinobi.guard_mission_participant_capacity()"
    )


def downgrade():
    """Refuse to erase typed join requests while they remain in the audit history."""
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM workflow.mission_request_details WHERE operation::text = 'join') THEN
                RAISE EXCEPTION 'mission join requests must be preserved before downgrade';
            END IF;
        END; $$;
    """
    )
    op.execute("DROP TRIGGER mission_participants_capacity ON shinobi.mission_participants")
    op.execute("DROP FUNCTION shinobi.guard_mission_participant_capacity()")
    op.drop_column("mission_request_details", "expected_mission_revision", schema="workflow")
    for name in (
        "missions_publication_state_valid",
        "missions_publication_audience_valid",
        "missions_revision_positive",
        "missions_max_participants_positive",
    ):
        op.drop_constraint(name, "missions", type_="check", schema="shinobi")
    op.drop_constraint("missions_creator_creation_key", "missions", type_="unique", schema="shinobi")
    op.drop_constraint(
        "missions_fk_created_by_user_id__telegram_users", "missions", type_="foreignkey", schema="shinobi"
    )
    for column in (
        "cancellation_reason",
        "revision",
        "creation_key",
        "created_by_user_id",
        "published_at",
        "publication_audience",
        "is_free",
        "max_participants",
    ):
        op.drop_column("missions", column, schema="shinobi")
    op.execute("ALTER TYPE workflow.mission_request_operation_enum RENAME TO mission_request_operation_enum_old")
    op.execute("CREATE TYPE workflow.mission_request_operation_enum AS ENUM ('create', 'complete', 'cancel')")
    op.execute(
        "ALTER TABLE workflow.mission_request_details ALTER COLUMN operation TYPE workflow.mission_request_operation_enum "
        "USING operation::text::workflow.mission_request_operation_enum"
    )
    op.execute("DROP TYPE workflow.mission_request_operation_enum_old")
