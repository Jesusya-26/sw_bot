# pylint: disable=too-few-public-methods
"""Village profiles, awareness, mission statistics, buildings, and budget ledger."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import (
    SCHEMA_AUTH,
    SCHEMA_VILLAGES,
    SCHEMA_WORKFLOW,
    TIMESTAMP_TZ,
    building_status_enum,
    created_at_column,
    identity_pk,
    mission_rank_enum,
    updated_at_column,
    village_budget_category_enum,
    village_status_enum,
)

__all__ = [
    "Village",
    "VillageAwareness",
    "VillageMissionStatistic",
    "BuildingType",
    "VillageBuilding",
    "VillageBudgetTransaction",
]


class Village(DeclarativeBase):
    """Represent a shinobi village with its public profile and economic settings."""

    __tablename__ = "villages"
    __table_args__ = (
        sa.UniqueConstraint("code", name="villages_code_key"),
        sa.CheckConstraint("budget_ryo >= 0", name="villages_budget_nonnegative"),
        sa.CheckConstraint("base_farms IS NULL OR base_farms >= 0", name="villages_base_farms_nonnegative"),
        sa.CheckConstraint("base_mines IS NULL OR base_mines >= 0", name="villages_base_mines_nonnegative"),
        {"schema": SCHEMA_VILLAGES},
    )

    village_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    full_name = sa.Column(sa.String(256), nullable=True)
    description = sa.Column(sa.Text(), nullable=True)
    leader_name = sa.Column(sa.String(256), nullable=True)
    budget_enabled = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    buildings_enabled = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("true"))
    budget_confirmed_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    base_farms = sa.Column(sa.Integer(), nullable=True)
    base_mines = sa.Column(sa.Integer(), nullable=True)
    source_storage_key = sa.Column(sa.String(1024), nullable=True)
    source_sha256 = sa.Column(sa.String(64), nullable=True)
    import_digest = sa.Column(sa.String(64), nullable=True)
    imported_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    status = sa.Column(village_status_enum, nullable=False, server_default=sa.text("'active'"))
    budget_ryo = sa.Column(sa.BigInteger(), nullable=False, server_default=sa.text("0"))
    created_at = created_at_column()
    updated_at = updated_at_column()


class VillageAwareness(DeclarativeBase):
    """Store one village's directional awareness of another village."""

    __tablename__ = "village_awareness"
    __table_args__ = (
        sa.CheckConstraint("source_village_id <> target_village_id", name="village_awareness_distinct_villages"),
        sa.CheckConstraint("value >= 0 AND value <= 10", name="village_awareness_value_range"),
        {"schema": SCHEMA_VILLAGES},
    )

    source_village_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_village_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"),
        primary_key=True,
    )
    value = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0"))
    updated_at = updated_at_column()


class VillageMissionStatistic(DeclarativeBase):
    """Store aggregate village mission outcomes by rank."""

    __tablename__ = "village_mission_statistics"
    __table_args__ = (
        sa.CheckConstraint("success_count >= 0 AND failure_count >= 0", name="village_mission_statistics_nonnegative"),
        {"schema": SCHEMA_VILLAGES},
    )

    village_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"),
        primary_key=True,
    )
    mission_rank = sa.Column(mission_rank_enum, primary_key=True)
    success_count = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0"))
    failure_count = sa.Column(sa.Integer(), nullable=False, server_default=sa.text("0"))
    updated_at = updated_at_column()


class BuildingType(DeclarativeBase):
    """Define a village building category used for organization and visibility."""

    __tablename__ = "building_types"
    __table_args__ = (sa.UniqueConstraint("code", name="building_types_code_key"), {"schema": SCHEMA_VILLAGES})

    building_type_id = identity_pk()
    code = sa.Column(sa.String(64), nullable=False)
    name = sa.Column(sa.String(128), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)


class VillageBuilding(DeclarativeBase):
    """Record one village building, its lore, effects, map position and operational state."""

    __tablename__ = "village_buildings"
    __table_args__ = (
        sa.UniqueConstraint("village_id", "name", name="village_buildings_village_name_key"),
        sa.UniqueConstraint("village_id", "import_key", name="village_buildings_village_import_key"),
        sa.UniqueConstraint("village_id", "village_building_id", name="village_buildings_village_id_key"),
        sa.ForeignKeyConstraint(
            ["village_id", "parent_building_id"],
            [
                f"{SCHEMA_VILLAGES}.village_buildings.village_id",
                f"{SCHEMA_VILLAGES}.village_buildings.village_building_id",
            ],
            name="village_buildings_parent_same_village_fk",
        ),
        sa.CheckConstraint(
            "parent_building_id IS NULL OR parent_building_id <> village_building_id",
            name="village_buildings_parent_not_self",
        ),
        sa.Index("village_buildings_village_status_idx", "village_id", "status"),
        sa.CheckConstraint(
            "(map_x IS NULL AND map_y IS NULL) OR "
            "(map_x IS NOT NULL AND map_y IS NOT NULL AND map_x > 0 AND map_y > 0)",
            name="village_buildings_map_cell_valid",
        ),
        {"schema": SCHEMA_VILLAGES},
    )

    village_building_id = identity_pk()
    village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"), nullable=False
    )
    building_type_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.building_types.building_type_id"), nullable=False
    )
    name = sa.Column(sa.String(256), nullable=False)
    description = sa.Column(sa.Text(), nullable=True)
    effect = sa.Column(sa.Text(), nullable=True)
    map_x = sa.Column(sa.Integer(), nullable=True)
    map_y = sa.Column(sa.Integer(), nullable=True)
    # Retained import metadata; current buildings have no gameplay hierarchy.
    parent_building_id = sa.Column(sa.BigInteger(), nullable=True)
    is_complex = sa.Column(sa.Boolean(), nullable=False, server_default=sa.text("false"))
    import_key = sa.Column(sa.String(256), nullable=True)
    source_url = sa.Column(sa.String(1024), nullable=True)
    status = sa.Column(building_status_enum, nullable=False, server_default=sa.text("'planned'"))
    last_visited_at = sa.Column(TIMESTAMP_TZ, nullable=True)
    source_request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="village_buildings_source_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at = created_at_column()
    updated_at = updated_at_column()


class VillageBudgetTransaction(DeclarativeBase):
    """Record a village treasury movement with its amount, source and resulting balance."""

    __tablename__ = "village_budget_transactions"
    __table_args__ = (
        sa.CheckConstraint("amount_ryo <> 0", name="village_budget_transactions_amount_nonzero"),
        sa.CheckConstraint("balance_before_ryo >= 0", name="village_budget_transactions_before_nonnegative"),
        sa.CheckConstraint("balance_after_ryo >= 0", name="village_budget_transactions_after_nonnegative"),
        sa.Index("village_budget_transactions_village_created_idx", "village_id", "created_at"),
        {"schema": SCHEMA_VILLAGES},
    )

    village_budget_transaction_id = identity_pk()
    village_id = sa.Column(
        sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"), nullable=False
    )
    amount_ryo = sa.Column(sa.BigInteger(), nullable=False)
    balance_before_ryo = sa.Column(sa.BigInteger(), nullable=False)
    balance_after_ryo = sa.Column(sa.BigInteger(), nullable=False)
    category = sa.Column(village_budget_category_enum, nullable=False)
    description = sa.Column(sa.Text(), nullable=False)
    request_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(
            f"{SCHEMA_WORKFLOW}.requests.request_id",
            name="village_budget_transactions_request_fk",
            use_alter=True,
        ),
        nullable=True,
    )
    created_by = sa.Column(sa.BigInteger(), sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id"), nullable=True)
    created_at = created_at_column()
