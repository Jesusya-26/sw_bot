"""Separate public special orders from private unique item definitions."""

# pylint: disable=invalid-name,no-member
import sqlalchemy as sa
from alembic import op

revision = "z9f8aaeee429"
down_revision = "y8e799ddd318"
branch_labels = None
depends_on = None

VALIDATE = """
CREATE OR REPLACE FUNCTION inventory.validate_item_ownership() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM inventory.inventory_items item
        JOIN inventory.item_templates template USING (item_template_id)
        JOIN shinobi.characters character USING (character_id)
        WHERE item.retired_at IS NULL AND template.catalog_kind = 'unique'
          AND character.user_id IS DISTINCT FROM template.owner_user_id
    ) OR EXISTS (
        SELECT 1 FROM inventory.item_templates variant
        JOIN inventory.item_templates base ON base.item_template_id IN (variant.base_template_id, variant.modifier_template_id)
        WHERE base.catalog_kind = 'unique'
          AND (variant.catalog_kind <> 'unique' OR variant.owner_user_id IS DISTINCT FROM base.owner_user_id)
    ) THEN
        RAISE EXCEPTION 'inventory_unique_item_owner' USING ERRCODE = '23514';
    END IF;
END; $$;
"""


def _deferred(include_scope):
    """Render the deferred validation trigger with or without unique item ownership checks."""
    return """
CREATE OR REPLACE FUNCTION inventory.validate_structure_deferred() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT (SELECT dirty FROM inventory.integrity_state WHERE singleton_id = 1) THEN
        RETURN NULL;
    END IF;
    PERFORM inventory.validate_structure();
    PERFORM inventory.validate_equipment();
    %s
    UPDATE inventory.integrity_state SET dirty = false WHERE singleton_id = 1;
    RETURN NULL;
END; $$;
""" % (
        "PERFORM inventory.validate_item_ownership();" if include_scope else ""
    )


def upgrade():
    """Distinguish shared special orders from unique items tied to an owning account."""
    op.add_column(
        "item_templates",
        sa.Column("catalog_kind", sa.String(24), nullable=False, server_default="standard"),
        schema="inventory",
    )
    op.add_column("item_templates", sa.Column("owner_user_id", sa.BigInteger(), nullable=True), schema="inventory")
    op.create_foreign_key(
        "item_templates_owner_user_id_fkey",
        "item_templates",
        "telegram_users",
        ["owner_user_id"],
        ["user_id"],
        source_schema="inventory",
        referent_schema="auth",
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "item_templates_catalog_kind_valid",
        "item_templates",
        "catalog_kind IN ('standard','special_order','unique')",
        schema="inventory",
    )
    op.create_check_constraint(
        "item_templates_private_owner_valid",
        "item_templates",
        "(catalog_kind = 'unique') = (owner_user_id IS NOT NULL)",
        schema="inventory",
    )
    # A previously accepted explicitly unique item can be scoped only with one proven owner.
    op.execute(
        """
        UPDATE inventory.item_templates template SET catalog_kind = 'unique', owner_user_id = known.owner
        FROM (
            SELECT item.item_template_id, min(character.user_id) AS owner
            FROM inventory.inventory_items item JOIN shinobi.characters character USING (character_id)
            GROUP BY item.item_template_id HAVING count(DISTINCT character.user_id) = 1
        ) known WHERE template.item_template_id = known.item_template_id AND template.name = 'Странный кулон'
    """
    )
    op.execute(VALIDATE)
    op.execute(_deferred(True))
    op.execute(
        """
        CREATE TRIGGER characters_item_owner_dirty BEFORE UPDATE OF user_id ON shinobi.characters
        FOR EACH ROW EXECUTE FUNCTION inventory.mark_structure_dirty();
    """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER characters_item_owner_check AFTER UPDATE OF user_id ON shinobi.characters
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION inventory.validate_structure_deferred();
    """
    )
    op.execute("SELECT inventory.validate_item_ownership()")


def downgrade():
    """Remove the item scope and ownership checks and restore the preceding integrity trigger."""
    op.execute("DROP TRIGGER characters_item_owner_check ON shinobi.characters")
    op.execute("DROP TRIGGER characters_item_owner_dirty ON shinobi.characters")
    op.execute(_deferred(False))
    op.execute("DROP FUNCTION inventory.validate_item_ownership()")
    op.drop_constraint("item_templates_private_owner_valid", "item_templates", schema="inventory")
    op.drop_constraint("item_templates_catalog_kind_valid", "item_templates", schema="inventory")
    op.drop_constraint("item_templates_owner_user_id_fkey", "item_templates", schema="inventory")
    op.drop_column("item_templates", "owner_user_id", schema="inventory")
    op.drop_column("item_templates", "catalog_kind", schema="inventory")
