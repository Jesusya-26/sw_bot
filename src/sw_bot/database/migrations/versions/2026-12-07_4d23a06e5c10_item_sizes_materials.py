"""Add craft materials and classify item size by catalog weight."""

# pylint: disable=invalid-name,no-member

import sqlalchemy as sa
from alembic import op

revision = "4d23a06e5c10"
down_revision = "39c5ce12b7a0"
branch_labels = None
depends_on = None


def upgrade():
    """Expand item categories and size classes, then fill known sizes."""
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE inventory.item_category_enum ADD VALUE IF NOT EXISTS 'materials'")
    op.execute("ALTER TABLE inventory.item_templates ADD COLUMN additional_user_ids jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.create_check_constraint(
        "item_templates_additional_users_valid",
        "item_templates",
        "jsonb_typeof(additional_user_ids) = 'array' AND "
        "(catalog_kind = 'unique' OR additional_user_ids = '[]'::jsonb)",
        schema="inventory",
    )
    op.execute(
        """CREATE OR REPLACE FUNCTION inventory.validate_item_ownership() RETURNS void
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM inventory.inventory_items item
                JOIN inventory.item_templates template USING (item_template_id)
                JOIN shinobi.characters character USING (character_id)
                WHERE item.retired_at IS NULL AND template.catalog_kind = 'unique'
                  AND character.user_id IS DISTINCT FROM template.owner_user_id
                  AND NOT (template.additional_user_ids ? character.user_id::text)
            ) OR EXISTS (
                SELECT 1 FROM inventory.item_templates variant
                JOIN inventory.item_templates base ON base.item_template_id IN
                    (variant.base_template_id, variant.modifier_template_id)
                WHERE base.catalog_kind = 'unique'
                  AND (variant.catalog_kind <> 'unique'
                    OR variant.owner_user_id IS DISTINCT FROM base.owner_user_id
                    OR variant.additional_user_ids IS DISTINCT FROM base.additional_user_ids)
            ) OR EXISTS (
                SELECT 1 FROM inventory.item_templates template,
                    jsonb_array_elements_text(template.additional_user_ids) AS extra(user_id)
                WHERE NOT EXISTS (
                    SELECT 1 FROM auth.telegram_users user_account
                    WHERE user_account.user_id::text = extra.user_id
                )
            ) THEN
                RAISE EXCEPTION 'inventory_unique_item_owner' USING ERRCODE = '23514';
            END IF;
        END; $$;"""
    )
    op.drop_constraint("item_templates_sealing_size_valid", "item_templates", schema="inventory")
    op.create_check_constraint(
        "item_templates_sealing_size_valid",
        "item_templates",
        "sealing_size_class IN ('small', 'regular', 'large', 'huge')",
        schema="inventory",
    )
    op.execute(
        sa.text(
            """UPDATE inventory.item_templates
               SET sealing_size_class = CASE
                   WHEN weight <= 1 THEN 'small'
                   WHEN weight <= 10 THEN 'regular'
                   WHEN weight <= 50 THEN 'large'
                   ELSE 'huge'
               END
               WHERE weight IS NOT NULL"""
        )
    )


def downgrade():
    """Keep the data and enum available if application code is rolled back."""
    raise NotImplementedError("Item size and material category data require an explicit restoration plan")
