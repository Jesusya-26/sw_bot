"""Link optional dossier changes to an accepted character post."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "l51ac8d00645"
down_revision = "k40fb7cff634"
branch_labels = None
depends_on = None


def upgrade():
    """Add an optional link from a dossier change request to the character's accepted post."""
    op.add_column("requests", sa.Column("basis_post_id", sa.BigInteger(), nullable=True), schema="workflow")
    op.create_foreign_key(
        "requests_basis_post_fk",
        "requests",
        "character_posts",
        ["basis_post_id"],
        ["post_id"],
        source_schema="workflow",
        referent_schema="shinobi",
    )
    op.add_column(
        "request_technique_effects",
        sa.Column(
            "learning_status",
            postgresql.ENUM(
                "learning",
                "known",
                "sealed",
                name="technique_learning_status_enum",
                schema="shinobi",
                create_type=False,
            ),
            nullable=True,
        ),
        schema="workflow",
    )
    op.add_column(
        "request_technique_effects", sa.Column("initial_training_posts", sa.Integer(), nullable=True), schema="workflow"
    )
    op.create_check_constraint(
        "request_technique_effects_initial_training_nonnegative",
        "request_technique_effects",
        "initial_training_posts IS NULL OR initial_training_posts >= 0",
        schema="workflow",
    )
    op.create_check_constraint(
        "request_technique_effects_grant_status_valid",
        "request_technique_effects",
        "learning_status IS NULL OR (action = 'grant' AND learning_status IN ('known', 'learning'))",
        schema="workflow",
    )
    op.create_check_constraint(
        "request_technique_effects_initial_training_valid",
        "request_technique_effects",
        "initial_training_posts IS NULL OR (action = 'grant' AND technique_kind = 'combat')",
        schema="workflow",
    )


def downgrade():
    """Remove the optional post link and its consistency checks."""
    op.drop_constraint(
        "request_technique_effects_initial_training_valid",
        "request_technique_effects",
        schema="workflow",
        type_="check",
    )
    op.drop_constraint(
        "request_technique_effects_grant_status_valid", "request_technique_effects", schema="workflow", type_="check"
    )
    op.drop_constraint(
        "request_technique_effects_initial_training_nonnegative",
        "request_technique_effects",
        schema="workflow",
        type_="check",
    )
    op.drop_column("request_technique_effects", "initial_training_posts", schema="workflow")
    op.drop_column("request_technique_effects", "learning_status", schema="workflow")
    op.drop_constraint("requests_basis_post_fk", "requests", schema="workflow", type_="foreignkey")
    op.drop_column("requests", "basis_post_id", schema="workflow")
