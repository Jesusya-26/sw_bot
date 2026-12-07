# pylint: disable=too-few-public-methods
"""Item catalog, concrete character-owned items, and item modifications."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    DECIMAL_VALUE,
    JSONB,
    SCHEMA_CORE,
    SCHEMA_INVENTORY,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    created_at_column,
    identity_pk,
    inventory_condition_enum,
    inventory_location_enum,
    inventory_modification_type_enum,
    item_category_enum,
    updated_at_column,
)

__all__ = ["ItemTemplate", "InventoryItem", "ItemModification"]


class ItemTemplate(DeclarativeBase):
    """Catalog values; missing measurements remain unknown until confirmed."""

    __tablename__ = "item_templates"
    __table_args__ = (
        sa.UniqueConstraint("code", name="item_templates_code_key"),
        sa.CheckConstraint(
            "catalog_kind IN ('standard','special_order','unique')", name="item_templates_catalog_kind_valid"
        ),
        sa.CheckConstraint(
            "(catalog_kind = 'unique') = (owner_user_id IS NOT NULL)", name="item_templates_private_owner_valid"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(additional_user_ids) = 'array' AND "
            "(catalog_kind = 'unique' OR additional_user_ids = '[]'::jsonb)",
            name="item_templates_additional_users_valid",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint("weight >= 0", name="item_templates_weight_nonnegative"),
        sa.CheckConstraint(
            "equipment_group IN ('helmet','armor','backpack','eyewear','respirator','outfit','weights')",
            name="item_templates_equipment_group_valid",
        ),
        sa.CheckConstraint("price_ryo IS NULL OR price_ryo >= 0", name="item_templates_price_nonnegative"),
        sa.CheckConstraint("pack_size > 0", name="item_templates_pack_size_positive"),
        sa.CheckConstraint("projectiles_per_unit > 0", name="item_templates_projectiles_positive"),
        sa.CheckConstraint("weapon_class >= 0", name="item_templates_weapon_class_nonnegative"),
        sa.CheckConstraint("armor_points >= 0", name="item_templates_armor_points_nonnegative"),
        sa.CheckConstraint(
            "equipped_stat_modifiers IS NULL OR inventory.valid_equipped_stat_modifiers(equipped_stat_modifiers)",
            name="item_templates_equipped_stat_modifiers_valid",
        ).ddl_if(dialect="postgresql"),
        sa.CheckConstraint(
            "base_template_id IS NULL OR base_template_id <> item_template_id", name="item_templates_base_not_self"
        ),
        sa.CheckConstraint(
            "modifier_template_id IS NULL OR modifier_template_id <> item_template_id",
            name="item_templates_modifier_not_self",
        ),
        sa.CheckConstraint(
            "(modifier_template_id IS NULL AND modifier_kind IS NULL) OR "
            "(base_template_id IS NOT NULL AND modifier_template_id IS NOT NULL AND modifier_kind IS NOT NULL "
            "AND modifier_kind IN ('poison','explosive_tag'))",
            name="item_templates_modifier_valid",
        ),
        sa.CheckConstraint(
            "sealing_size_class IN ('small', 'regular', 'large', 'huge')", name="item_templates_sealing_size_valid"
        ),
        sa.CheckConstraint(
            "(is_container AND (capacity IS NULL OR capacity > 0)) OR (NOT is_container AND capacity IS NULL)",
            name="item_templates_container_capacity_valid",
        ),
        {"schema": SCHEMA_INVENTORY},
    )

    item_template_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    catalog_kind = sa.Column(sa.String(24), nullable=False, server_default=sa.text("'standard'"))
    owner_user_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey("auth.telegram_users.user_id", ondelete="RESTRICT"), nullable=True
    )
    additional_user_ids = sa.Column(JSONB(none_as_null=True), nullable=False, server_default=sa.text("'[]'::jsonb"))
    category = sa.Column(item_category_enum, nullable=True)
    weight = sa.Column(DECIMAL_VALUE, nullable=True)
    price_ryo = sa.Column(sa.BigInteger(), nullable=True)
    pack_size = sa.Column(DECIMAL_VALUE, nullable=True)
    is_stackable = sa.Column(sa.Boolean(), nullable=True)
    # NULL inherits a base definition; an unspecified root is not wearable.
    is_wearable = sa.Column(sa.Boolean(), nullable=True)
    equipment_group = sa.Column(sa.String(32), nullable=True)
    is_container = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    capacity = sa.Column(DECIMAL_VALUE, nullable=True)
    sealing_size_class = sa.Column(sa.String(16), nullable=True)
    is_artifact = sa.Column(sa.Boolean(), nullable=True)
    # This factor counts launcher capacity, independently of purchase pack size.
    projectiles_per_unit = sa.Column(DECIMAL_VALUE, nullable=True)
    weapon_class = sa.Column(DECIMAL_VALUE, nullable=True)
    armor_points = sa.Column(DECIMAL_VALUE, nullable=True)
    # NULL inherits the base template; an empty object explicitly disables inherited bonuses.
    equipped_stat_modifiers = sa.Column(JSONB(none_as_null=True), nullable=True)
    is_chakra_conductive = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    base_template_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id"), nullable=True
    )
    modifier_template_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id"), nullable=True
    )
    modifier_kind = sa.Column(sa.String(24), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)
    is_active = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))


class InventoryItem(DeclarativeBase):
    """An owned item with exactly one root location or typed parent placement."""

    __tablename__ = "inventory_items"
    __table_args__ = (
        sa.UniqueConstraint("inventory_item_id", "character_id", name="inventory_items_id_character_key"),
        sa.ForeignKeyConstraint(
            ["parent_item_id", "character_id"],
            [
                f"{SCHEMA_INVENTORY}.inventory_items.inventory_item_id",
                f"{SCHEMA_INVENTORY}.inventory_items.character_id",
            ],
            name="inventory_items_parent_same_character_fk",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("quantity > 0", name="inventory_items_quantity_positive"),
        sa.CheckConstraint("retired_at IS NULL OR retired_at >= created_at", name="inventory_items_retired_time_valid"),
        sa.CheckConstraint(
            "placement_kind IN ('stored', 'mounted', 'sealed')", name="inventory_items_placement_kind_valid"
        ),
        sa.CheckConstraint(
            "parent_item_id IS NOT NULL OR (placement_kind = 'stored' AND compartment_index IS NULL)",
            name="inventory_items_root_placement_valid",
        ),
        sa.CheckConstraint("compartment_index > 0", name="inventory_items_compartment_positive"),
        sa.CheckConstraint(
            "NOT is_deployed OR (parent_item_id IS NULL AND location = 'carried')",
            name="inventory_items_deployed_root_only",
        ),
        sa.CheckConstraint(
            "durability IS NULL OR (durability >= 0 AND durability <= 100)",
            name="inventory_items_durability_range",
        ),
        sa.CheckConstraint(
            "(parent_item_id IS NULL AND location IS NOT NULL) OR (parent_item_id IS NOT NULL AND location IS NULL)",
            name="inventory_items_root_or_parent",
        ),
        sa.CheckConstraint(
            "equipment_slot IS NULL OR (parent_item_id IS NULL AND location IS NOT DISTINCT FROM 'equipped')",
            name="inventory_items_equipment_slot_valid",
        ),
        sa.Index("inventory_items_character_location_idx", "character_id", "location"),
        sa.Index("inventory_items_parent_idx", "parent_item_id"),
        {"schema": SCHEMA_INVENTORY},
    )

    inventory_item_id = identity_pk()
    character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    item_template_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_INVENTORY}.item_templates.item_template_id"), nullable=False
    )
    parent_item_id = sa.Column(sa.BigInteger(), nullable=True)
    placement_kind = sa.Column(sa.String(16), nullable=False, server_default=sa.text("'stored'"))
    compartment_index = sa.Column(sa.Integer(), nullable=True)
    # A deployed item is physically outside its owner, even while on their loadout.
    is_deployed = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    location = sa.Column(inventory_location_enum, nullable=True)
    # Optional source description; equipped location does not require a named body slot.
    equipment_slot = sa.Column(sa.String(64), nullable=True)
    quantity = sa.Column(DECIMAL_VALUE, nullable=False, server_default=sa.text("1"))
    condition = sa.Column(inventory_condition_enum, nullable=True)
    durability = sa.Column(sa.Numeric(5, 2), nullable=True)
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="inventory_items_source_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at = created_at_column()
    updated_at = updated_at_column()
    retired_at = sa.Column(TIMESTAMP_TZ, nullable=True)


class ItemModification(DeclarativeBase):
    """Record one alteration on an inventory instance with optional historical author and technique attribution."""

    __tablename__ = "item_modifications"
    __table_args__ = (
        sa.CheckConstraint("author_ninjutsu >= 0", name="item_modifications_author_ninjutsu_nonnegative"),
        sa.CheckConstraint("technique_owner_ninjutsu >= 0", name="item_modifications_owner_ninjutsu_nonnegative"),
        sa.Index("item_modifications_item_idx", "inventory_item_id"),
        {"schema": SCHEMA_INVENTORY},
    )

    item_modification_id = identity_pk()
    inventory_item_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_INVENTORY}.inventory_items.inventory_item_id", ondelete="CASCADE"),
        nullable=False,
    )
    modification_type = sa.Column(inventory_modification_type_enum, nullable=False)
    name = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=False)
    author_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="SET NULL"), nullable=True
    )
    author_label = sa.Column(sa.Text(), nullable=True)
    author_ninjutsu = sa.Column(sa.Numeric(10, 3), nullable=True)
    technique_owner_character_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="SET NULL"), nullable=True
    )
    technique_owner_ninjutsu = sa.Column(sa.Numeric(10, 3), nullable=True)
    properties = sa.Column(JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="item_modifications_source_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at = created_at_column()
