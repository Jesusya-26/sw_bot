"""Persist dynamic building placements and explicitly shared atlas visibility."""

import sqlalchemy as sa
from alembic import op

revision = "79c2e6acb4b1"
down_revision = "7e306f4b39d1"
branch_labels = None
depends_on = None

SCHEMA = "villages"


def upgrade():
    """Create independent atlas records alongside the legacy building coordinates."""
    op.create_table(
        "atlas_building_placements",
        sa.Column(
            "building_id",
            sa.BigInteger(),
            sa.ForeignKey("villages.village_buildings.village_building_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("layer", sa.String(8), nullable=False),
        sa.Column("area_id", sa.BigInteger(), nullable=False),
        sa.Column("q", sa.Integer(), nullable=False),
        sa.Column("r", sa.Integer(), nullable=False),
        sa.UniqueConstraint("layer", "area_id", "q", "r", name="atlas_building_placements_cell_key"),
        sa.CheckConstraint(
            "(layer = 'world' AND area_id = 0) OR (layer = 'village' AND area_id > 0)",
            name="atlas_building_placements_scope",
        ),
        schema=SCHEMA,
    )
    op.create_table(
        "atlas_building_viewers",
        sa.Column(
            "building_id",
            sa.BigInteger(),
            sa.ForeignKey("villages.village_buildings.village_building_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "village_id",
            sa.BigInteger(),
            sa.ForeignKey("villages.villages.village_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        schema=SCHEMA,
    )
    op.create_index("atlas_building_viewers_village_idx", "atlas_building_viewers", ["village_id"], schema=SCHEMA)


def downgrade():
    """Remove separate atlas records while preserving ordinary building data."""
    op.drop_table("atlas_building_viewers", schema=SCHEMA)
    op.drop_table("atlas_building_placements", schema=SCHEMA)
