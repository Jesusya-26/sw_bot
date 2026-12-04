# pylint: disable=invalid-name,no-member
"""Store historical author statistics separately from character identities."""

import re
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa
from alembic import op

revision = "p95e01444a89"
down_revision = "o84df1033978"
branch_labels = None
depends_on = None

_TABLES = (
    ("item_modifications", "author_ninjutsu", "author_label", "item_modification_id", "author"),
    ("sealed_techniques", "sealed_by_ninjutsu", "sealed_by_label", "sealed_technique_id", "sealer"),
)
_ANNOTATION = re.compile(r"(?:\(\s*|\[\s*)(?:нин|nin)\s*=\s*([+]?\d+(?:[.,]\d+)?)\s*[)\]]\s*$", re.IGNORECASE)


def _historical_number(label):
    """Read the author's historical Ninjutsu from an explicit annotation on a legacy signature."""
    match = _ANNOTATION.search(label or "")
    if not match:
        return None
    try:
        number = Decimal(match.group(1).replace(",", "."))
        if number < 10_000_000 and number == number.quantize(Decimal(".001")):
            return number
    except InvalidOperation:
        pass
    return None


def upgrade() -> None:
    """Backfill explicit signatures only; never infer character links or current stats."""
    connection = op.get_bind()
    for table, actor_stat, actor_label, primary_key, actor_name in _TABLES:
        for name in (actor_stat, "technique_owner_ninjutsu"):
            op.add_column(table, sa.Column(name, sa.Numeric(10, 3), nullable=True), schema="inventory")
        op.add_column(
            table, sa.Column("technique_owner_character_id", sa.BigInteger(), nullable=True), schema="inventory"
        )
        op.create_foreign_key(
            f"{table}_technique_owner_fk",
            table,
            "characters",
            ["technique_owner_character_id"],
            ["character_id"],
            source_schema="inventory",
            referent_schema="shinobi",
            ondelete="SET NULL",
        )
        for name, role in ((actor_stat, actor_name), ("technique_owner_ninjutsu", "owner")):
            op.create_check_constraint(
                f"{table}_{role}_ninjutsu_nonnegative", table, f"{name} >= 0", schema="inventory"
            )
        owner_expression = (
            "properties ->> 'technique_owner_label'" if table == "item_modifications" else "technique_owner_label"
        )
        rows = connection.execute(
            sa.text(f"SELECT {primary_key}, {actor_label}, {owner_expression} AS owner_label FROM inventory.{table}")
        ).mappings()
        updates = []
        for row in rows:
            actor = _historical_number(row[actor_label])
            owner = _historical_number(row["owner_label"])
            if actor is not None or owner is not None:
                updates.append({"row_id": row[primary_key], "actor": actor, "owner": owner})
        if updates:
            if table == "sealed_techniques":
                op.execute("ALTER TABLE inventory.sealed_techniques DISABLE TRIGGER b_inventory_structure_history")
            connection.execute(
                sa.text(
                    f"UPDATE inventory.{table} SET {actor_stat}=:actor, "
                    f"technique_owner_ninjutsu=:owner WHERE {primary_key}=:row_id"
                ),
                updates,
            )
            if table == "sealed_techniques":
                op.execute("SET CONSTRAINTS ALL IMMEDIATE")
                op.execute("ALTER TABLE inventory.sealed_techniques ENABLE TRIGGER b_inventory_structure_history")


def downgrade() -> None:
    """Remove added fields while preserving the original labels and actor links."""
    for table, actor_stat, _, _, actor_name in reversed(_TABLES):
        for role in ("owner", actor_name):
            op.drop_constraint(f"{table}_{role}_ninjutsu_nonnegative", table, schema="inventory", type_="check")
        op.drop_constraint(f"{table}_technique_owner_fk", table, schema="inventory", type_="foreignkey")
        for name in ("technique_owner_character_id", "technique_owner_ninjutsu", actor_stat):
            op.drop_column(table, name, schema="inventory")
