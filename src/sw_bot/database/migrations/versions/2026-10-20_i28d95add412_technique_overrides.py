"""Preserve explicit upkeep and add a named control requirement reference."""

# Alembic installs operation methods on its module proxy at runtime.
# pylint: disable=no-member,invalid-name

import sqlalchemy as sa
from alembic import op

revision = "i28d95add412"
down_revision = "h17c84fcc301"
branch_labels = None
depends_on = None

TABLES = (
    ("shinobi", "combat_techniques", "combat_techniques_classification_valid", "combat_techniques"),
    (
        "workflow",
        "combat_technique_request_details",
        "combat_technique_request_classification_valid",
        "combat_technique_request",
    ),
)
PREVIOUS_CLASSIFICATION = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND ("
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'craft', 'sealing'))))"
)
CLASSIFICATION = (
    "technique_subtype IS NULL OR (technique_type IS NOT NULL AND (technique_subtype = 'craft' OR "
    "(technique_type = 'support' AND technique_subtype IN "
    "('cloning', 'mode', 'concealment', 'maneuver', 'summon', 'genjutsu', 'terrain')) OR "
    "(technique_type = 'special' AND technique_subtype IN "
    "('puppetry', 'sensory', 'medical', 'sealing'))))"
)
TRIGGER = """
CREATE OR REPLACE FUNCTION shinobi.derive_combat_costs() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    derived_maintenance numeric;
BEGIN
    NEW.activation_chakra_cost := CASE NEW.rank::text
        WHEN 'E' THEN 5 WHEN 'D' THEN 7 WHEN 'C' THEN 8
        WHEN 'B' THEN 10 WHEN 'A' THEN 15 WHEN 'S' THEN 20 ELSE NULL END;
    derived_maintenance := CASE
        WHEN NEW.maintenance_enabled OR NEW.technique_subtype IN ('mode','concealment','sensory')
        THEN ceil(NEW.activation_chakra_cost / 2) ELSE NULL END;
    IF TG_OP = 'INSERT' THEN
        IF NEW.maintenance_cost_override IS NULL AND NEW.maintenance_chakra_cost IS NOT NULL
            AND NEW.maintenance_chakra_cost IS DISTINCT FROM derived_maintenance THEN
            NEW.maintenance_cost_override := NEW.maintenance_chakra_cost;
        END IF;
    ELSIF NEW.maintenance_cost_override IS NOT DISTINCT FROM OLD.maintenance_cost_override
        AND NEW.maintenance_chakra_cost IS DISTINCT FROM OLD.maintenance_chakra_cost
        AND (OLD.maintenance_cost_override IS NOT NULL OR NEW.maintenance_chakra_cost IS NULL
            OR NEW.maintenance_chakra_cost IS DISTINCT FROM derived_maintenance) THEN
        NEW.maintenance_cost_override := NEW.maintenance_chakra_cost;
    END IF;
    NEW.maintenance_chakra_cost := coalesce(NEW.maintenance_cost_override, derived_maintenance);
    IF NEW.chakra_control_stat_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM shinobi.stat_types s
        LEFT JOIN shinobi.elements e ON e.element_id = s.element_id
        WHERE s.stat_type_id = NEW.chakra_control_stat_id AND s.kind = 'chakra_control'
        AND (s.element_id IS NULL OR (e.is_active AND e.has_chakra_control AND NOT e.is_dojutsu AND e.code <> 'sakon_ukon'))
        AND NOT EXISTS (SELECT 1 FROM shinobi.elements disabled
            WHERE s.code = disabled.code || '_control'
            AND (NOT disabled.is_active OR NOT disabled.has_chakra_control OR disabled.is_dojutsu OR disabled.code = 'sakon_ukon'))
    ) THEN
        RAISE EXCEPTION 'Invalid technique chakra control kind' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""
PREVIOUS_TRIGGER = """
CREATE OR REPLACE FUNCTION shinobi.derive_combat_costs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.activation_chakra_cost := CASE NEW.rank::text
        WHEN 'E' THEN 5 WHEN 'D' THEN 7 WHEN 'C' THEN 8
        WHEN 'B' THEN 10 WHEN 'A' THEN 15 WHEN 'S' THEN 20 ELSE NULL END;
    NEW.maintenance_chakra_cost := CASE
        WHEN NEW.maintenance_enabled OR NEW.technique_subtype IN ('mode','concealment','sensory')
        THEN ceil(NEW.activation_chakra_cost / 2) ELSE NULL END;
    RETURN NEW;
END $$
"""


def upgrade():
    # Add nullable state without rewriting catalog facts or submitted request details.
    """Preserve explicit upkeep overrides and link chakra requirements to a named control stat."""
    for schema, table, classification, prefix in TABLES:
        op.add_column(table, sa.Column("maintenance_cost_override", sa.Numeric(12, 3), nullable=True), schema=schema)
        op.add_column(table, sa.Column("chakra_control_stat_id", sa.BigInteger(), nullable=True), schema=schema)
        op.create_check_constraint(
            f"{prefix}_maintenance_override_nonnegative", table, "maintenance_cost_override >= 0", schema=schema
        )
        op.create_foreign_key(
            f"{prefix}_chakra_control_stat_fkey",
            table,
            "stat_types",
            ["chakra_control_stat_id"],
            ["stat_type_id"],
            source_schema=schema,
            referent_schema="shinobi",
        )
        op.drop_constraint(classification, table, type_="check", schema=schema)
        op.create_check_constraint(classification, table, CLASSIFICATION, schema=schema)
    op.execute(TRIGGER)


def downgrade():
    """Restore the previous technique upkeep and chakra requirement representation."""
    op.execute(PREVIOUS_TRIGGER)
    for schema, table, classification, prefix in reversed(TABLES):
        op.drop_constraint(classification, table, type_="check", schema=schema)
        op.create_check_constraint(classification, table, PREVIOUS_CLASSIFICATION, schema=schema)
        op.drop_constraint(f"{prefix}_chakra_control_stat_fkey", table, type_="foreignkey", schema=schema)
        op.drop_constraint(f"{prefix}_maintenance_override_nonnegative", table, type_="check", schema=schema)
        op.drop_column(table, "chakra_control_stat_id", schema=schema)
        op.drop_column(table, "maintenance_cost_override", schema=schema)
