"""Drop the superseded stat view and the detached inventory validator."""

from alembic import op

from sw_bot.database.migrations.inventory_canonical_sql import RETIREMENT_SQL

revision = "8f9a12c3d4e5"
down_revision = "79c2e6acb4b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Drop unreferenced objects while refusing to remove catalog dependents."""
    op.execute("DROP VIEW shinobi.character_stat_totals_v RESTRICT")
    op.execute("DROP FUNCTION inventory.validate_retirement() RESTRICT")


def downgrade() -> None:
    """Restore both predecessor definitions without altering stored data."""
    op.execute(RETIREMENT_SQL)
    op.execute(
        """
        CREATE VIEW shinobi.character_stat_totals_v AS
        SELECT cs.character_id,
               cs.stat_type_id,
               st.code AS stat_code,
               st.name AS stat_name,
               st.kind AS stat_kind,
               cs.base_value,
               cs.bonus_value,
               cs.temporary_value,
               cs.base_value + cs.bonus_value + cs.temporary_value AS total_value
        FROM shinobi.character_stats AS cs
        JOIN shinobi.stat_types AS st ON st.stat_type_id = cs.stat_type_id
        """
    )
