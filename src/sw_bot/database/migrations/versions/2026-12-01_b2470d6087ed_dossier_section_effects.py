# pylint: disable=missing-module-docstring,invalid-name
"""Persist reviewed stat, feature, technique and statistics section changes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b2470d6087ed"
down_revision = "e31caa910f24"
branch_labels = None
depends_on = None

SCHEMA = "workflow"
STATS = "request_stat_effects"
REPUTATION = "request_reputation_effects"
FEATURES = "request_feature_effects"
TECHNIQUES = "request_technique_effects"
COUNTERS = "request_statistics_effects"
TECHNIQUE_ACTION = "workflow.technique_effect_action_enum"
REQUEST_SHAPE = "workflow.validate_request_shape(bigint,workflow.request_type_enum)"
GRANT_CHECKS = {
    "request_technique_effects_grant_status_valid": "learning_status IS NULL OR (action = 'grant' AND learning_status IN ('known', 'learning'))",
    "request_technique_effects_initial_training_valid": "initial_training_posts IS NULL OR (action = 'grant' AND technique_kind = 'combat')",
}


def upgrade():
    """Keep the original effect rows and add revision-bound absolute corrections."""
    op.add_column(STATS, sa.Column("mode", sa.String(8)), schema=SCHEMA)
    op.add_column(STATS, sa.Column("value", sa.Numeric(12, 3)), schema=SCHEMA)
    op.add_column(STATS, sa.Column("expected_value", sa.Numeric(12, 3)), schema=SCHEMA)
    op.add_column(REPUTATION, sa.Column("expected_value", sa.Numeric(12, 3)), schema=SCHEMA)
    op.drop_constraint("request_stat_effects_delta_nonzero", STATS, schema=SCHEMA, type_="check")
    op.alter_column(STATS, "delta", nullable=True, schema=SCHEMA)
    op.create_check_constraint(
        "request_stat_effects_mode_valid",
        STATS,
        "(mode IS NULL AND delta IS NOT NULL AND delta <> 0 AND value IS NULL) OR "
        "(mode IS NOT NULL AND mode = 'set' AND delta IS NULL)",
        schema=SCHEMA,
    )
    op.add_column(FEATURES, sa.Column("expected_state", postgresql.JSONB), schema=SCHEMA)
    op.add_column(TECHNIQUES, sa.Column("changes", postgresql.JSONB), schema=SCHEMA)
    op.add_column(TECHNIQUES, sa.Column("expected_state", postgresql.JSONB), schema=SCHEMA)
    op.execute(f"ALTER TYPE {TECHNIQUE_ACTION} ADD VALUE 'update'")
    op.create_table(
        COUNTERS,
        sa.Column("request_statistics_effect_id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "request_id",
            sa.BigInteger(),
            sa.ForeignKey("workflow.requests.request_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("character_id", sa.BigInteger(), sa.ForeignKey("shinobi.characters.character_id"), nullable=False),
        sa.Column("mission_rank", postgresql.ENUM(name="mission_rank_enum", schema="shinobi", create_type=False)),
        sa.Column("counter", sa.String(24), nullable=False),
        sa.Column("count", sa.Integer()),
        sa.Column("expected_count", sa.Integer()),
        sa.CheckConstraint(
            "(mission_rank IS NULL AND counter IN ('wins', 'losses', 'draws')) OR "
            "(mission_rank IS NOT NULL AND counter IN ('success_count', 'failure_count'))",
            name="request_statistics_effects_counter_valid",
        ),
        sa.CheckConstraint("count >= 0 AND expected_count >= 0", name="request_statistics_effects_nonnegative"),
        schema=SCHEMA,
    )
    op.create_index("request_statistics_effects_request_idx", COUNTERS, ["request_id"], schema=SCHEMA)
    op.execute(
        "CREATE TRIGGER request_statistics_effects_guard_mutation BEFORE INSERT OR UPDATE OR DELETE "
        "ON workflow.request_statistics_effects FOR EACH ROW EXECUTE FUNCTION workflow.guard_request_child()"
    )
    op.execute(f"ALTER FUNCTION {REQUEST_SHAPE} RENAME TO validate_request_shape_before_statistics")
    op.execute(
        """
        CREATE FUNCTION workflow.validate_request_shape(p_request_id bigint, p_request_type workflow.request_type_enum)
        RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            IF p_request_type = 'manual_adjustment' AND EXISTS (
                SELECT 1 FROM workflow.request_statistics_effects WHERE request_id = p_request_id
            ) THEN RETURN; END IF;
            PERFORM workflow.validate_request_shape_before_statistics(p_request_id, p_request_type);
        END $$;
        """
    )


def downgrade():
    """Only restore the old schema when it can retain all approved effects."""
    op.execute(
        f"""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM workflow.{COUNTERS})
                OR EXISTS (SELECT 1 FROM workflow.{STATS} WHERE mode IS NOT NULL OR expected_value IS NOT NULL)
                OR EXISTS (SELECT 1 FROM workflow.{REPUTATION} WHERE expected_value IS NOT NULL)
                OR EXISTS (SELECT 1 FROM workflow.{FEATURES} WHERE expected_state IS NOT NULL)
                OR EXISTS (SELECT 1 FROM workflow.{TECHNIQUES}
                           WHERE action::text = 'update' OR expected_state IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot remove approved dossier section history';
            END IF;
        END $$;
        """
    )
    op.execute(f"DROP FUNCTION {REQUEST_SHAPE}")
    op.execute(
        "ALTER FUNCTION workflow.validate_request_shape_before_statistics(bigint,workflow.request_type_enum) "
        "RENAME TO validate_request_shape"
    )
    op.drop_table(COUNTERS, schema=SCHEMA)
    for constraint in GRANT_CHECKS:
        op.drop_constraint(constraint, TECHNIQUES, schema=SCHEMA, type_="check")
    op.execute(f"ALTER TYPE {TECHNIQUE_ACTION} RENAME TO technique_effect_action_enum_with_update")
    op.execute(f"CREATE TYPE {TECHNIQUE_ACTION} AS ENUM ('grant', 'remove', 'progress')")
    op.execute(
        f"ALTER TABLE workflow.{TECHNIQUES} ALTER COLUMN action TYPE {TECHNIQUE_ACTION} "
        f"USING (action::text::{TECHNIQUE_ACTION})"
    )
    op.execute("DROP TYPE workflow.technique_effect_action_enum_with_update")
    for constraint, expression in GRANT_CHECKS.items():
        op.create_check_constraint(constraint, TECHNIQUES, expression, schema=SCHEMA)
    op.drop_column(TECHNIQUES, "expected_state", schema=SCHEMA)
    op.drop_column(TECHNIQUES, "changes", schema=SCHEMA)
    op.drop_column(FEATURES, "expected_state", schema=SCHEMA)
    op.drop_column(REPUTATION, "expected_value", schema=SCHEMA)
    op.drop_constraint("request_stat_effects_mode_valid", STATS, schema=SCHEMA, type_="check")
    op.create_check_constraint("request_stat_effects_delta_nonzero", STATS, "delta <> 0", schema=SCHEMA)
    op.alter_column(STATS, "delta", nullable=False, schema=SCHEMA)
    for column in ("mode", "value", "expected_value"):
        op.drop_column(STATS, column, schema=SCHEMA)
