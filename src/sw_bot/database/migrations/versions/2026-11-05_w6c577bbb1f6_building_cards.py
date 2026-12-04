"""Separate building lore and effects, restrict staff and prepare grid placement."""

# Alembic exposes operations dynamically; this revision owns its frozen text splitter.
# pylint: disable=invalid-name,no-member
import re

import sqlalchemy as sa
from alembic import op

revision = "w6c577bbb1f6"
down_revision = "v5b466aaa0e5"
branch_labels = None
depends_on = None

_HEADING = re.compile(r"^(?:эффект(?:ы)?|бонус(?:ы)?)(?:\s*[:—–-]\s*|\s*$)", re.IGNORECASE)
_NPC = re.compile(r"\[NPC\]", re.IGNORECASE)
# These reviewed paragraphs introduce mechanics in the original Konoha export.
_REVIEWED_STARTS = {
    "konoha:building:10": "На каждый ранг вступившего",
    "konoha:building:17": "⏫ ПОВЫШЕНИЕ РЕПУТАЦИИ",
    "konoha:building:94": "САБОТАЖ И ЛИКВИДАЦИЯ",
    "konoha:building:92": "Плата:",
    "konoha:building:114": "Добро пожаловать в аптеку!",
    "konoha:building:115": "Как и аптека, лавка должна пополняться.",
}
_REVIEWED_LORE_STARTS = {
    "konoha:building:21": "Хозяйка мастерской:",
    "konoha:building:42": "За жизнью этого зеленого царства",
}


def _split_building_text(text: str | None, *, import_key: str | None = None) -> tuple[str | None, str | None]:
    """Keep unclassified prose as lore; never infer numeric effects from narrative text."""
    if not text:
        return text, None
    lore, effects = [], []
    in_effect = False
    for paragraph in text.split("\n\n"):
        stripped = re.sub(r"^[^А-Яа-яA-Za-z]+", "", paragraph.strip())
        heading = _HEADING.match(stripped)
        reviewed = _REVIEWED_STARTS.get(import_key or "")
        lore_start = _REVIEWED_LORE_STARTS.get(import_key or "")
        if _NPC.search(paragraph[:100]) or (lore_start and paragraph.startswith(lore_start)):
            in_effect = False
        elif heading or stripped.startswith("Механика исследования:") or (reviewed and paragraph.startswith(reviewed)):
            in_effect = True
            if heading:
                paragraph = stripped[heading.end() :]
        if paragraph.strip():
            (effects if in_effect else lore).append(paragraph)
    return "\n\n".join(lore) or None, "\n\n".join(effects) or None


def upgrade() -> None:
    """Separate building lore and effects, remove complex grouping and add map placement fields."""
    op.add_column("village_buildings", sa.Column("effect", sa.Text(), nullable=True), schema="villages")
    op.add_column("village_buildings", sa.Column("map_x", sa.Integer(), nullable=True), schema="villages")
    op.add_column("village_buildings", sa.Column("map_y", sa.Integer(), nullable=True), schema="villages")
    op.create_check_constraint(
        "village_buildings_map_cell_valid",
        "village_buildings",
        "(map_x IS NULL AND map_y IS NULL) OR (map_x IS NOT NULL AND map_y IS NOT NULL AND map_x > 0 AND map_y > 0)",
        schema="villages",
    )
    connection = op.get_bind()
    rows = list(
        connection.execute(
            sa.text("SELECT village_building_id, import_key, description FROM villages.village_buildings")
        ).mappings()
    )
    for row in rows:
        description, effect = _split_building_text(row["description"], import_key=row["import_key"])
        if (description, effect) != (row["description"], None):
            connection.execute(
                sa.text(
                    "UPDATE villages.village_buildings SET description=:description,effect=:effect WHERE village_building_id=:id"
                ),
                {"description": description, "effect": effect, "id": row["village_building_id"]},
            )
    op.execute("INSERT INTO villages.building_types(code,name) VALUES('other','Прочие') ON CONFLICT(code) DO NOTHING")
    op.execute(
        """UPDATE villages.village_buildings b SET building_type_id=other.building_type_id
        FROM villages.building_types old, villages.building_types other
        WHERE b.building_type_id=old.building_type_id AND old.code='complex' AND other.code='other'"""
    )
    op.execute("UPDATE villages.building_types SET name='Оперативные' WHERE code='operational'")
    # Old imported staff rows are not an assignment to an operational department.
    op.execute(
        """DELETE FROM villages.building_staff s USING villages.village_buildings b, villages.building_types t
        WHERE s.village_building_id=b.village_building_id AND b.building_type_id=t.building_type_id AND t.code<>'operational'"""
    )
    op.execute(
        """CREATE FUNCTION villages.require_operational_building_staff() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM villages.building_staff s JOIN villages.village_buildings b USING(village_building_id)
                   JOIN villages.building_types t USING(building_type_id)
                   WHERE b.village_building_id=NEW.village_building_id AND t.code<>'operational') THEN
            RAISE EXCEPTION 'Only operational buildings may have staff';
        END IF;
        RETURN NULL;
    END; $$"""
    )
    op.execute(
        """CREATE CONSTRAINT TRIGGER building_staff_operational
        AFTER INSERT OR UPDATE ON villages.building_staff DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION villages.require_operational_building_staff()"""
    )
    op.execute(
        """CREATE CONSTRAINT TRIGGER building_type_staff_operational
        AFTER UPDATE ON villages.village_buildings DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION villages.require_operational_building_staff()"""
    )


def downgrade() -> None:
    """Restore the previous village building structure and staff rules."""
    raise RuntimeError("Building text was separated and staff normalized; restore the pre-upgrade backup to downgrade")
