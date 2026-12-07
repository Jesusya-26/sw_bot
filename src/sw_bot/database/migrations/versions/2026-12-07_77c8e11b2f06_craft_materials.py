"""Create inert material equivalents for craftable public equipment."""

# pylint: disable=invalid-name,no-member

from alembic import op

revision = "77c8e11b2f06"
down_revision = "4d23a06e5c10"
branch_labels = None
depends_on = None


def upgrade():
    """Keep the source item's weight, price and order scope without copying its effects."""
    op.execute(
        """
        INSERT INTO inventory.item_templates
            (code, name, category, weight, price_ryo, pack_size, is_stackable,
             is_wearable, is_container, sealing_size_class, is_active,
             catalog_kind, description)
        SELECT 'materials_' || substr(md5(source.code), 1, 32),
               source.name || ' (Материалы)', 'materials', source.weight,
               source.price_ryo, source.pack_size, true, false, false,
               source.sealing_size_class, source.is_active, source.catalog_kind,
               'Материалы для изготовления «' || source.name || '». '
               || 'Не являются готовым предметом.'
        FROM inventory.item_templates source
        WHERE source.is_active
          AND source.catalog_kind IN ('standard', 'special_order')
          AND source.category::text IN
              ('weapon', 'ammo', 'armor', 'clothing', 'medicine', 'fuinjutsu', 'scroll')
          AND source.name NOT LIKE 'Бронекостюм%'
          AND source.name NOT IN ('Уникальные алгоритмы', 'Контракт призыва')
          AND NOT EXISTS (
              SELECT 1 FROM inventory.item_templates existing
              WHERE existing.code = 'materials_' || substr(md5(source.code), 1, 32)
          )
        """
    )


def downgrade():
    """Retain issued material definitions on application rollback."""
    raise NotImplementedError("Craft materials may already be referenced by inventory")
