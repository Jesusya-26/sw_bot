"""Add passive worn-item stat modifiers without rewriting stored character stats."""

# Alembic installs operation methods dynamically and requires these revision names.
# pylint: disable=no-member,invalid-name

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "t39245888ec3"
down_revision = "s28134777db2"
branch_labels = None
depends_on = None


VALIDATE_MODIFIERS = """
CREATE FUNCTION inventory.valid_equipped_stat_modifiers(modifiers jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
DECLARE
    entry record;
    count_entries integer := 0;
    amount numeric;
BEGIN
    IF jsonb_typeof(modifiers) <> 'object' THEN
        RETURN false;
    END IF;
    FOR entry IN SELECT key, value FROM jsonb_each(modifiers) LOOP
        count_entries := count_entries + 1;
        IF count_entries > 64 OR entry.key !~ '^[a-z][a-z0-9_]{0,63}$'
            OR jsonb_typeof(entry.value) <> 'number' THEN
            RETURN false;
        END IF;
        amount := entry.value::text::numeric;
        IF amount <> trunc(amount) OR amount < -2147483648 OR amount > 2147483647 THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END $$
"""


PASSIVE_SEEDS = """
UPDATE inventory.item_templates AS template
SET equipped_stat_modifiers = confirmed.modifiers
FROM (VALUES
    ('sw_dccaedbe0103f39f8a945242', 'Утяжелители', '{"agility": -10}'::jsonb),
    ('sw_ae4766afef28a28459fecd0a', 'Спортивный костюм', '{"agility": 5}'::jsonb),
    ('sw_0f773992e1359e19935fe479', 'Обычный тяжёлый доспех', '{"agility": -5}'::jsonb),
    ('sw_337cd2c0eb5f81ac9f4010a6', 'Тяжелый шлем', '{"perception": -5}'::jsonb),
    ('sw_a9528b883081db6f09efe322', 'Бронекостюм «Ястреб»', '{"agility": 10}'::jsonb),
    ('sw_744d4755e4f8430af0c6cb33', 'Бронекостюм «Филин»', '{"agility": -10}'::jsonb)
) AS confirmed(code, name, modifiers)
WHERE template.code = confirmed.code AND template.name = confirmed.name AND template.equipped_stat_modifiers IS NULL
"""


def upgrade():
    """Keep variant maps NULL so they inherit the nearest explicit base definition."""
    op.add_column("item_templates", sa.Column("equipped_stat_modifiers", JSONB(none_as_null=True)), schema="inventory")
    op.execute(VALIDATE_MODIFIERS)
    op.create_check_constraint(
        "item_templates_equipped_stat_modifiers_valid",
        "item_templates",
        "equipped_stat_modifiers IS NULL OR inventory.valid_equipped_stat_modifiers(equipped_stat_modifiers)",
        schema="inventory",
    )
    # Only unconditional worn effects are seeded; attack/drug/removal effects stay descriptive.
    op.execute(PASSIVE_SEEDS)


def downgrade():
    """Remove equipment-driven stat modifiers from catalog definitions."""
    op.drop_constraint("item_templates_equipped_stat_modifiers_valid", "item_templates", schema="inventory")
    op.drop_column("item_templates", "equipped_stat_modifiers", schema="inventory")
    op.execute("DROP FUNCTION inventory.valid_equipped_stat_modifiers(jsonb)")
