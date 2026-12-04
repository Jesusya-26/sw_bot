"""Allow generic puppet components with no specialized installation role."""

from alembic import op

revision = "d53f7fc32c18"
down_revision = "b2470d6087ed"
branch_labels = None
depends_on = None

TABLE = "puppet_component_profiles"
SCHEMA = "inventory"
KIND_CHECK = "puppet_component_profiles_kind_valid"
EXISTING_KINDS = "'body', 'mobility', 'mobility_upgrade', 'mechanism', 'chakra_core', 'extra_limb'"


def _replace_kind_check(kinds):
    """Replace the allowed component kinds atomically with the migration."""
    op.drop_constraint(KIND_CHECK, TABLE, schema=SCHEMA, type_="check")
    op.create_check_constraint(KIND_CHECK, TABLE, f"component_kind IN ({kinds})", schema=SCHEMA)


def upgrade():
    """Accept generic components without changing any existing profile."""
    _replace_kind_check(EXISTING_KINDS + ", 'other'")


def downgrade():
    """Restore the old check only when it accepts all persisted profiles."""
    _replace_kind_check(EXISTING_KINDS)
