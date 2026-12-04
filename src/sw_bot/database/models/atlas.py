"""Persist atlas building locations and per-village visibility grants."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import SCHEMA_VILLAGES


class AtlasBuildingPlacement(DeclarativeBase):
    """Reserve one atlas cell for one existing building."""

    __tablename__ = "atlas_building_placements"
    __table_args__ = (
        sa.UniqueConstraint("layer", "area_id", "q", "r", name="atlas_building_placements_cell_key"),
        sa.CheckConstraint(
            "(layer = 'world' AND area_id = 0) OR (layer = 'village' AND area_id > 0)",
            name="atlas_building_placements_scope",
        ),
        {"schema": SCHEMA_VILLAGES},
    )

    building_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_buildings.village_building_id", ondelete="CASCADE"),
        primary_key=True,
    )
    layer = sa.Column(sa.String(8), nullable=False)
    area_id = sa.Column(sa.BigInteger(), nullable=False)
    q = sa.Column(sa.Integer(), nullable=False)
    r = sa.Column(sa.Integer(), nullable=False)


class AtlasBuildingViewer(DeclarativeBase):
    """Allow players from another village to see a selected building on the atlas."""

    __tablename__ = "atlas_building_viewers"
    __table_args__ = (
        sa.Index("atlas_building_viewers_village_idx", "village_id"),
        {"schema": SCHEMA_VILLAGES},
    )

    building_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.village_buildings.village_building_id", ondelete="CASCADE"),
        primary_key=True,
    )
    village_id = sa.Column(
        sa.BigInteger(),
        sa.ForeignKey(f"{SCHEMA_VILLAGES}.villages.village_id", ondelete="CASCADE"),
        primary_key=True,
    )
