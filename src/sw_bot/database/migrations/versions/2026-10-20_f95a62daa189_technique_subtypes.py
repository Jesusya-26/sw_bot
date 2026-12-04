"""Preserve source-backed combat technique subtypes without reclassifying legacy entries."""

from alembic import op

revision = "f95a62daa189"
down_revision = "e84f51c99078"
branch_labels = None
depends_on = None

CLASSIFICATION_CHECK = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND ("
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'craft', 'sealing'))))"
)


def upgrade() -> None:
    """Add the expanded classification vocabulary for combat technique subtypes."""
    for schema, table, constraint in (
        ("shinobi", "combat_techniques", "combat_techniques_classification_valid"),
        ("workflow", "combat_technique_request_details", "combat_technique_request_classification_valid"),
    ):
        op.execute(f"ALTER TABLE {schema}.{table} ADD COLUMN technique_subtype VARCHAR(32)")
        op.execute(f"ALTER TABLE {schema}.{table} ADD CONSTRAINT {constraint} CHECK ({CLASSIFICATION_CHECK})")


def downgrade() -> None:
    """Restore the preceding combat technique subtype contract."""
    for schema, table, constraint in (
        ("workflow", "combat_technique_request_details", "combat_technique_request_classification_valid"),
        ("shinobi", "combat_techniques", "combat_techniques_classification_valid"),
    ):
        op.execute(f"ALTER TABLE {schema}.{table} DROP CONSTRAINT {constraint}")
        op.execute(f"ALTER TABLE {schema}.{table} DROP COLUMN technique_subtype")
