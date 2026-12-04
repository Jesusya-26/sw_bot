"""Preserve custom activation costs and intersect optional technique restrictions."""

# Alembic installs operation methods dynamically and requires these revision names.
# pylint: disable=no-member,invalid-name

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "s28134777db2"
down_revision = "r17023666ca1"
branch_labels = None
depends_on = None

COST_TRIGGER = """
CREATE OR REPLACE FUNCTION shinobi.derive_combat_costs() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    derived_maintenance numeric;
BEGIN
    NEW.activation_chakra_cost := coalesce(NEW.activation_cost_override, CASE NEW.rank::text
        WHEN 'E' THEN 5 WHEN 'D' THEN 7 WHEN 'C' THEN 8
        WHEN 'B' THEN 10 WHEN 'A' THEN 15 WHEN 'S' THEN 20 ELSE NULL END);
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

ACCESS_TRIGGER = """
CREATE FUNCTION shinobi.check_combat_technique_access() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    technique shinobi.combat_techniques%ROWTYPE;
    recipient shinobi.characters%ROWTYPE;
BEGIN
    SELECT * INTO technique FROM shinobi.combat_techniques
        WHERE combat_technique_id = NEW.combat_technique_id FOR SHARE;
    SELECT * INTO recipient FROM shinobi.characters
        WHERE character_id = NEW.character_id FOR SHARE;
    IF (technique.clan_id IS NOT NULL AND technique.clan_id IS DISTINCT FROM recipient.clan_id)
        OR (technique.owner_character_id IS NOT NULL AND technique.owner_character_id IS DISTINCT FROM NEW.character_id)
    THEN
        RAISE EXCEPTION 'Technique access denied for character' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$
"""


def upgrade():
    """Add combat technique import records and the access and activation override fields."""
    for schema, table in (("shinobi", "combat_techniques"), ("workflow", "combat_technique_request_details")):
        op.add_column(table, sa.Column("activation_cost_override", sa.Numeric(12, 3)), schema=schema)
    op.create_check_constraint(
        "combat_techniques_activation_override_nonnegative",
        "combat_techniques",
        "activation_cost_override >= 0",
        schema="shinobi",
    )
    op.add_column("combat_techniques", sa.Column("clan_id", sa.BigInteger()), schema="shinobi")
    op.add_column("combat_techniques", sa.Column("owner_character_id", sa.BigInteger()), schema="shinobi")
    for field, target, key in (("clan_id", "clans", "clan_id"), ("owner_character_id", "characters", "character_id")):
        op.create_foreign_key(
            f"combat_techniques_{field}_fkey",
            "combat_techniques",
            target,
            [field],
            [key],
            source_schema="shinobi",
            referent_schema="shinobi",
            ondelete="RESTRICT",
        )
    op.create_table(
        "combat_technique_imports",
        sa.Column("source_key", sa.String(64), primary_key=True),
        sa.Column(
            "combat_technique_id",
            sa.BigInteger(),
            sa.ForeignKey("shinobi.combat_techniques.combat_technique_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("definition_sha256", sa.String(64), nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        schema="workflow",
    )
    op.execute(COST_TRIGGER)
    op.execute(ACCESS_TRIGGER)
    op.execute(
        """CREATE TRIGGER character_combat_techniques_access
        BEFORE INSERT OR UPDATE OF character_id, combat_technique_id ON shinobi.character_combat_techniques
        FOR EACH ROW EXECUTE FUNCTION shinobi.check_combat_technique_access()"""
    )


def downgrade():
    """Restore technique classification and access fields from the preceding revision."""
    op.execute("DROP TRIGGER character_combat_techniques_access ON shinobi.character_combat_techniques")
    op.execute("DROP FUNCTION shinobi.check_combat_technique_access()")
    op.execute(
        COST_TRIGGER.replace("coalesce(NEW.activation_cost_override, CASE", "CASE").replace(
            "ELSE NULL END);", "ELSE NULL END;", 1
        )
    )
    op.drop_table("combat_technique_imports", schema="workflow")
    for field in ("owner_character_id", "clan_id"):
        op.drop_constraint(f"combat_techniques_{field}_fkey", "combat_techniques", schema="shinobi", type_="foreignkey")
        op.drop_column("combat_techniques", field, schema="shinobi")
    op.drop_constraint(
        "combat_techniques_activation_override_nonnegative", "combat_techniques", schema="shinobi", type_="check"
    )
    for schema, table in (("workflow", "combat_technique_request_details"), ("shinobi", "combat_techniques")):
        op.drop_column(table, "activation_cost_override", schema=schema)
