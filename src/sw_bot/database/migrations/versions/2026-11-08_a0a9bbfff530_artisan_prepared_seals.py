"""Persist a reviewed artisan/Fuinjutsu preparation on one consumable seal."""

# pylint: disable=invalid-name,no-member,protected-access
import sqlalchemy as sa
from alembic import op

from sw_bot.database.migrations.inventory_instances_sql import _STRUCTURE_SQL

revision = "a0a9bbfff530"
down_revision = "z9f8aaeee429"
branch_labels = None
depends_on = None

# Keep cargo exclusivity outside this alternative; a ready seal grants no item storage.
OLD = """profile.storage_kind IS DISTINCT FROM 'sealing'
                OR profile.allows_techniques IS DISTINCT FROM true
                OR profile.max_technique_rank IS NULL OR technique.rank IS NULL
                OR technique.rank > profile.max_technique_rank
                OR (profile.technique_specialization IN ('attack','defense')
                    AND technique.technique_type::text IS DISTINCT FROM profile.technique_specialization)"""
NEW = (
    """(NOT filling.is_artisan_prepared AND (
                """
    + OLD
    + """))
                OR (filling.is_artisan_prepared AND (
                    carrier.quantity <> 1 OR filling.source_feature_id IS NOT NULL
                    OR filling.sealed_by_ninjutsu IS NULL
                    OR (filling.sealed_by_character_id IS NULL AND nullif(btrim(filling.sealed_by_label),'') IS NULL)
                    OR EXISTS (SELECT 1 FROM inventory.instance_sealing_profiles personal
                               WHERE personal.inventory_item_id = carrier.inventory_item_id)
                    OR NOT EXISTS (SELECT 1 FROM shinobi.combat_techniques operation
                        WHERE operation.combat_technique_id = filling.sealing_technique_id
                          AND operation.combat_technique_id <> filling.technique_id
                          AND operation.rank IS NOT NULL AND technique.rank IS NOT NULL
                          AND operation.rank >= technique.rank)
                ))"""
)


def upgrade():
    """Record historical preparation without requiring a registered, unchanged maker."""
    op.add_column(
        "sealed_techniques",
        sa.Column("is_artisan_prepared", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema="inventory",
    )
    if _STRUCTURE_SQL.count(OLD) != 1:
        raise RuntimeError("Frozen carrier guard does not match the artisan seal migration")
    op.execute(sa.text(_STRUCTURE_SQL.replace(OLD, NEW)))
    op.execute(sa.text("SELECT inventory.validate_structure()"))


def downgrade():
    """Require explicit removal of accepted prepared seals before losing provenance."""
    op.execute(
        sa.text(
            """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM inventory.sealed_techniques WHERE is_artisan_prepared) THEN
            RAISE EXCEPTION 'Cannot remove accepted artisan preparation history';
        END IF;
    END $$"""
        )
    )
    op.execute(sa.text(_STRUCTURE_SQL))
    op.drop_column("sealed_techniques", "is_artisan_prepared", schema="inventory")
