"""Add rank costs, equipment composition and readable lineage fields."""

# Alembic installs operation methods on its module proxy at runtime.
# pylint: disable=no-member

import sqlalchemy as sa
from alembic import op

revision = "h17c84fcc301"
down_revision = "g06b73ebb290"
branch_labels = None
depends_on = None

CLASS_SEEDS = [
    {
        "code": "medic",
        "name": "Медик",
        "description": "Позволяет изучать и применять лечебные техники, восстанавливать стойкость и лечить " "ранения.",
    },
    {
        "code": "sensor",
        "name": "Сенсор",
        "description": "Позволяет изучать и применять сенсорные техники: чувствовать чакру и отслеживать её "
        "источники.",
    },
    {
        "code": "puppeteer",
        "name": "Кукловод",
        "description": "Позволяет изучать техники кукловода и управлять марионетками с помощью нитей чакры.",
    },
    {
        "code": "ranged_fighter_ninjutsu",
        "name": "Боец дальнего боя (Ниндзюцу)",
        "description": "При каждом получении: +1 к Ниндзюцу и его пределу; +1 к контролю одной выбранной базовой "
        "стихии. Бонусы повторных получений складываются.",
    },
    {
        "code": "ranged_fighter_kenjutsu",
        "name": "Боец дальнего боя (Кендзюцу)",
        "description": "При каждом получении: +1 к Кендзюцу и его пределу; +1 к контролю Ян. Бонусы повторных "
        "получений складываются.",
    },
    {
        "code": "ranged_fighter_genjutsu",
        "name": "Боец дальнего боя (Гендзюцу)",
        "description": "При каждом получении: +1 к Гендзюцу и его пределу; +1 к контролю Инь. Бонусы повторных "
        "получений складываются.",
    },
    {
        "code": "melee_fighter_taijutsu",
        "name": "Боец ближнего боя (Тайдзюцу)",
        "description": "При каждом получении: +1 к Тайдзюцу и его пределу; +1 к контролю Ян. Бонусы повторных "
        "получений складываются.",
    },
    {
        "code": "melee_fighter_kenjutsu",
        "name": "Боец ближнего боя (Кендзюцу)",
        "description": "При каждом получении: +1 к Кендзюцу и его пределу; +1 к контролю Ян. Бонусы повторных "
        "получений складываются.",
    },
    {
        "code": "melee_fighter_endurance",
        "name": "Боец ближнего боя (Стойкость)",
        "description": "При каждом получении: +1 к Стойкости и её пределу; +1 к контролю простой чакры. Бонусы "
        "повторных получений складываются.",
    },
]

COST_TRIGGER = """
CREATE FUNCTION shinobi.derive_combat_costs() RETURNS trigger LANGUAGE plpgsql AS $$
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
    """Add computed chakra costs, equipment composition and readable clan and lineage fields."""
    for table, schema, constraint in (
        ("combat_techniques", "shinobi", "combat_techniques_attack_speed_valid"),
        ("combat_technique_request_details", "workflow", "combat_technique_request_attack_speed_valid"),
    ):
        op.add_column(
            table,
            sa.Column("maintenance_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            schema=schema,
        )
        op.add_column(table, sa.Column("attack_speed", sa.String(16), nullable=True), schema=schema)
        op.create_check_constraint(
            constraint,
            table,
            "attack_speed IS NULL OR (technique_type IS NOT NULL AND technique_type = 'attack' AND attack_speed IN ('low','medium','fast','superfast'))",
            schema=schema,
        )
    op.add_column("clans", sa.Column("bonuses", sa.Text(), nullable=True), schema="shinobi")
    op.add_column("elements", sa.Column("bonuses", sa.Text(), nullable=True), schema="shinobi")
    op.add_column(
        "elements",
        sa.Column("has_chakra_control", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema="shinobi",
    )
    op.add_column(
        "elements", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()), schema="shinobi"
    )
    op.add_column(
        "classes", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()), schema="shinobi"
    )
    op.add_column("stat_types", sa.Column("element_id", sa.BigInteger(), nullable=True), schema="shinobi")
    op.create_foreign_key(
        "stat_types_element_id_fkey",
        "stat_types",
        "elements",
        ["element_id"],
        ["element_id"],
        source_schema="shinobi",
        referent_schema="shinobi",
    )
    op.create_unique_constraint("stat_types_element_key", "stat_types", ["element_id"], schema="shinobi")
    op.create_check_constraint(
        "stat_types_element_control_only",
        "stat_types",
        "element_id IS NULL OR kind = 'chakra_control'",
        schema="shinobi",
    )
    for column in (
        sa.Column("armor_points", sa.Numeric(12, 3), nullable=True),
        sa.Column("is_chakra_conductive", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("base_template_id", sa.BigInteger(), nullable=True),
        sa.Column("modifier_template_id", sa.BigInteger(), nullable=True),
        sa.Column("modifier_kind", sa.String(24), nullable=True),
    ):
        op.add_column("item_templates", column, schema="inventory")
    for name in ("base_template_id", "modifier_template_id"):
        op.create_foreign_key(
            f"item_templates_{name}_fkey",
            "item_templates",
            "item_templates",
            [name],
            ["item_template_id"],
            source_schema="inventory",
            referent_schema="inventory",
        )
    for name, expression in (
        ("armor_points_nonnegative", "armor_points >= 0"),
        ("base_not_self", "base_template_id IS NULL OR base_template_id <> item_template_id"),
        ("modifier_not_self", "modifier_template_id IS NULL OR modifier_template_id <> item_template_id"),
        (
            "modifier_valid",
            "(modifier_template_id IS NULL AND modifier_kind IS NULL) OR (base_template_id IS NOT NULL AND modifier_template_id IS NOT NULL AND modifier_kind IS NOT NULL AND modifier_kind IN ('poison','explosive_tag'))",
        ),
    ):
        op.create_check_constraint("item_templates_" + name, "item_templates", expression, schema="inventory")
    # Submitted request details stay immutable; backfill only shared definitions.
    op.execute(
        "UPDATE shinobi.combat_techniques SET maintenance_enabled = maintenance_chakra_cost > 0 WHERE maintenance_chakra_cost > 0 AND coalesce(technique_subtype, '') NOT IN ('mode','concealment','sensory')"
    )
    for entry in CLASS_SEEDS:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO shinobi.classes (code,name,description,is_active) VALUES (:code,:name,:description,true) ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name,description=EXCLUDED.description,is_active=true"
            ),
            entry,
        )
    op.execute("UPDATE shinobi.classes SET is_active=false WHERE code IN ('ranged_fighter','melee_fighter')")
    op.execute(COST_TRIGGER)
    op.execute(
        "CREATE TRIGGER derive_combat_costs BEFORE INSERT OR UPDATE ON shinobi.combat_techniques FOR EACH ROW EXECUTE FUNCTION shinobi.derive_combat_costs()"
    )
    op.execute(
        "CREATE TRIGGER derive_combat_request_costs BEFORE INSERT OR UPDATE ON workflow.combat_technique_request_details FOR EACH ROW EXECUTE FUNCTION shinobi.derive_combat_costs()"
    )
    op.execute("UPDATE shinobi.combat_techniques SET rank = rank")
    op.execute("UPDATE shinobi.elements SET has_chakra_control=false WHERE is_dojutsu OR code='sakon_ukon'")
    op.execute(
        "UPDATE shinobi.stat_types s SET element_id=e.element_id, name=e.name FROM shinobi.elements e WHERE s.code=e.code || '_control' AND s.kind='chakra_control'"
    )


def downgrade():
    """Remove catalog rule fields and restore the preceding table constraints."""
    op.execute("DROP TRIGGER derive_combat_request_costs ON workflow.combat_technique_request_details")
    op.execute("DROP TRIGGER derive_combat_costs ON shinobi.combat_techniques")
    op.execute("DROP FUNCTION shinobi.derive_combat_costs()")
    for name in ("armor_points_nonnegative", "base_not_self", "modifier_not_self", "modifier_valid"):
        op.drop_constraint("item_templates_" + name, "item_templates", type_="check", schema="inventory")
    for name in ("base_template_id", "modifier_template_id"):
        op.drop_constraint(f"item_templates_{name}_fkey", "item_templates", type_="foreignkey", schema="inventory")
    for name in ("armor_points", "is_chakra_conductive", "base_template_id", "modifier_template_id", "modifier_kind"):
        op.drop_column("item_templates", name, schema="inventory")
    op.drop_constraint("stat_types_element_control_only", "stat_types", type_="check", schema="shinobi")
    op.drop_constraint("stat_types_element_key", "stat_types", type_="unique", schema="shinobi")
    op.drop_constraint("stat_types_element_id_fkey", "stat_types", type_="foreignkey", schema="shinobi")
    op.drop_column("stat_types", "element_id", schema="shinobi")
    op.drop_column("classes", "is_active", schema="shinobi")
    for name in ("bonuses", "has_chakra_control", "is_active"):
        op.drop_column("elements", name, schema="shinobi")
    op.drop_column("clans", "bonuses", schema="shinobi")
    for table, schema, constraint in (
        ("combat_techniques", "shinobi", "combat_techniques_attack_speed_valid"),
        ("combat_technique_request_details", "workflow", "combat_technique_request_attack_speed_valid"),
    ):
        op.drop_constraint(constraint, table, type_="check", schema=schema)
        op.drop_column(table, "attack_speed", schema=schema)
        op.drop_column(table, "maintenance_enabled", schema=schema)
