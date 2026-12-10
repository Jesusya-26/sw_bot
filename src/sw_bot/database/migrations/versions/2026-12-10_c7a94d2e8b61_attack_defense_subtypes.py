"""Allow explicit attack and defense technique subtypes."""

from alembic import op

revision = "c7a94d2e8b61"
down_revision = "4d23a06e5c10"
branch_labels = None
depends_on = None

OLD_CHECK = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND (technique_subtype = 'craft' OR "
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'sealing'))))"
)
NEW_CHECK = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND (technique_subtype = 'craft' OR "
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'sealing')) OR "
    "(technique_type = 'attack' AND technique_subtype IN "
    "('attack_strike', 'attack_spear', 'attack_tempering', 'attack_projectile', "
    "'attack_multiple_projectiles', 'attack_stream', 'attack_gust', 'attack_field', "
    "'attack_throwing', 'attack_hound', 'attack_lasso')) OR "
    "(technique_type = 'defense' AND technique_subtype IN "
    "('defense_tempering', 'defense_wall', 'defense_dome', 'defense_half_dome'))))"
)


def _replace(check):
    for schema, table, name in (
        ("shinobi", "combat_techniques", "combat_techniques_classification_valid"),
        ("workflow", "combat_technique_request_details", "combat_technique_request_classification_valid"),
    ):
        op.execute(f"ALTER TABLE {schema}.{table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE {schema}.{table} ADD CONSTRAINT {name} CHECK ({check})")


def upgrade():
    """Expand allowed subtype pairs without changing technique data."""
    _replace(NEW_CHECK)


def downgrade():
    """Restore the previous classification vocabulary."""
    _replace(OLD_CHECK)
