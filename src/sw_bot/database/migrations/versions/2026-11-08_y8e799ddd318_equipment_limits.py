"""Define wearable catalog items and enforce exclusive worn-equipment groups."""

# Alembic supplies operations dynamically and requires these revision names.
# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "y8e799ddd318"
down_revision = "x7d688ccc207"
branch_labels = None
depends_on = None

GROUP_CHECK = "equipment_group IN ('helmet','armor','backpack','eyewear','respirator','outfit','weights')"

SEEDS = """
UPDATE inventory.item_templates AS template
SET is_wearable = true, equipment_group = confirmed.equipment_group
FROM (VALUES
    ('sw_a9528b883081db6f09efe322', 'Бронекостюм «Ястреб»', 'armor'),
    ('sw_744d4755e4f8430af0c6cb33', 'Бронекостюм «Филин»', 'armor'),
    ('sw_dccaedbe0103f39f8a945242', 'Утяжелители', 'weights'),
    ('sw_ae4766afef28a28459fecd0a', 'Спортивный костюм', 'outfit'),
    ('sw_6204586c558f3729b859d04b', 'Бронежилет Чунина', 'armor'),
    ('sw_37f7a4a344bfe874f3224dc8', 'Кольчуга шиноби', 'armor'),
    ('sw_0f773992e1359e19935fe479', 'Обычный тяжёлый доспех', 'armor'),
    ('sw_ade486dd310b16623de25cfa', 'Защитные очки', 'eyewear'),
    ('sw_e5f134413b90c221c2c535ef', 'Маска', 'respirator'),
    ('sw_1d1145579ffcd89fca76abe9', 'Железный респиратор', 'respirator'),
    ('sw_b14ebbf10e90ce64715107c3', 'Шлем', 'helmet'),
    ('sw_337cd2c0eb5f81ac9f4010a6', 'Тяжелый шлем', 'helmet'),
    ('sw_11a655268d29553b07760dd2', 'Рюкзак', 'backpack'),
    ('sw_e777071bd0d0701a8084764a', 'Большой рюкзак', 'backpack'),
    ('sw_e7f2d6a9826df89c5e3e3af3', 'Усовершенствованный протез конечности', NULL),
    ('sw_7b457d94230e98df0979ed66', 'Протез конечности из дерева', NULL),
    ('sw_eeaa78178ebf7a61d4d17c8e', 'Протез конечности из стали', NULL),
    ('import_9ed2278980864c7684a89d68', 'Странный кулон', NULL)
) AS confirmed(code, name, equipment_group)
WHERE template.code = confirmed.code AND template.name = confirmed.name
"""

RULE_FUNCTION = """
CREATE FUNCTION inventory.equipment_rule(template_id bigint)
RETURNS TABLE (is_wearable boolean, equipment_group text)
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE ancestors AS (
        SELECT t.item_template_id, t.base_template_id, t.is_wearable, t.equipment_group,
               0 AS depth, ARRAY[t.item_template_id] AS seen
        FROM inventory.item_templates t WHERE t.item_template_id = $1
        UNION ALL
        SELECT t.item_template_id, t.base_template_id, t.is_wearable, t.equipment_group,
               a.depth + 1, a.seen || t.item_template_id
        FROM ancestors a JOIN inventory.item_templates t ON t.item_template_id = a.base_template_id
        WHERE NOT t.item_template_id = ANY(a.seen)
    )
    SELECT COALESCE((SELECT a.is_wearable FROM ancestors a WHERE a.is_wearable IS NOT NULL
                     ORDER BY a.depth LIMIT 1), false),
           (SELECT a.equipment_group::text FROM ancestors a WHERE a.equipment_group IS NOT NULL
            ORDER BY a.depth LIMIT 1)
$$
"""

VALIDATION = """
CREATE FUNCTION inventory.validate_equipment() RETURNS void LANGUAGE plpgsql AS $$
DECLARE exclusive_group text;
BEGIN
    IF EXISTS (
        SELECT 1 FROM inventory.inventory_items i
        CROSS JOIN LATERAL inventory.equipment_rule(i.item_template_id) r
        WHERE i.location = 'equipped' AND i.parent_item_id IS NULL AND i.retired_at IS NULL
          AND NOT r.is_wearable
    ) THEN RAISE EXCEPTION 'equipment_not_wearable' USING ERRCODE = '23514'; END IF;
    IF EXISTS (SELECT 1 FROM inventory.inventory_items
               WHERE location = 'equipped' AND parent_item_id IS NULL AND retired_at IS NULL AND quantity <> 1)
    THEN RAISE EXCEPTION 'equipment_singleton' USING ERRCODE = '23514'; END IF;
    SELECT r.equipment_group INTO exclusive_group
    FROM inventory.inventory_items i
    CROSS JOIN LATERAL inventory.equipment_rule(i.item_template_id) r
    WHERE i.location = 'equipped' AND i.parent_item_id IS NULL AND i.retired_at IS NULL
      AND r.equipment_group IS NOT NULL
    GROUP BY i.character_id, r.equipment_group HAVING count(*) > 1
    ORDER BY i.character_id, r.equipment_group LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'equipment_group_limit:%', exclusive_group USING ERRCODE = '23514';
    END IF;
END $$
"""


def deferred_validation(*, equipment):
    """Retain the existing shared write mutex and one validation pass per transaction."""
    return """
CREATE OR REPLACE FUNCTION inventory.validate_structure_deferred() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (SELECT dirty FROM inventory.integrity_state WHERE singleton_id = 1) THEN RETURN NULL; END IF;
    PERFORM inventory.validate_structure();
    %s
    UPDATE inventory.integrity_state SET dirty = false WHERE singleton_id = 1;
    RETURN NULL;
END $$
""" % (
        "PERFORM inventory.validate_equipment();" if equipment else ""
    )


def upgrade():
    """Unknown roots deny wearing; variants inherit their nearest explicit rules."""
    op.add_column("item_templates", sa.Column("is_wearable", sa.Boolean()), schema="inventory")
    op.add_column("item_templates", sa.Column("equipment_group", sa.String(32)), schema="inventory")
    op.create_check_constraint(
        "item_templates_equipment_group_valid", "item_templates", GROUP_CHECK, schema="inventory"
    )
    op.execute(SEEDS)
    op.execute(RULE_FUNCTION)
    op.execute(VALIDATION)
    op.execute("SELECT inventory.validate_equipment()")
    op.execute(deferred_validation(equipment=True))


def downgrade():
    """Remove only equipment definitions and guards, preserving all inventory history."""
    op.execute(deferred_validation(equipment=False))
    op.execute("DROP FUNCTION inventory.validate_equipment()")
    op.execute("DROP FUNCTION inventory.equipment_rule(bigint)")
    op.drop_constraint("item_templates_equipment_group_valid", "item_templates", schema="inventory", type_="check")
    op.drop_column("item_templates", "equipment_group", schema="inventory")
    op.drop_column("item_templates", "is_wearable", schema="inventory")
