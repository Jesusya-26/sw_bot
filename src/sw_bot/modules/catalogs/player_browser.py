"""Read the player-visible slice of each catalog without administrative scope."""

from decimal import Decimal
from functools import lru_cache

import sqlalchemy as sa

from sw_bot.database import models as db
from sw_bot.modules.catalogs.admin_contract import field_specs
from sw_bot.modules.catalogs.admin_listing import matching_rows
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.technique_access import TECHNIQUES, character_visibility, player_character
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS, normalize_combat_values
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS
from sw_bot.modules.characters.hidden_mechanics import visible_mechanics

KINDS = {
    "item": (db.ItemTemplate, db.ItemTemplate.item_template_id, "category"),
    "combat": (*TECHNIQUES["combat"], "technique_type"),
    "social": (*TECHNIQUES["social"], "category"),
    "clan": (db.Clan, db.Clan.clan_id, "affiliation_kind"),
    "element": (db.Element, db.Element.element_id, "kind"),
}
PAGE_SIZE = 24


@lru_cache(maxsize=len(KINDS))
def _choices(kind, field):
    """Return localized labels for the requested catalog choice field."""
    spec = next(spec for spec in field_specs(kind) if spec["path"] == f"fields.{field}")
    return {entry["value"]: entry["label"] for entry in spec["choices"]}


async def _visible(connection, user_id, kind):
    """Return visibility predicates for the catalog kind and the player's active character."""
    if kind in TECHNIQUES:
        character = await player_character(connection, user_id)
        return character_visibility(character, kind=kind)
    if kind == "item":
        return sa.and_(
            db.ItemTemplate.is_active.is_(True),
            sa.or_(
                db.ItemTemplate.catalog_kind != "unique",
                db.ItemTemplate.owner_user_id == user_id,
                sa.cast(db.ItemTemplate.additional_user_ids, sa.Text).contains(f'"{user_id}"'),
            ),
        )
    model, _, _ = KINDS[kind]
    return model.is_active.is_(True) if hasattr(model, "is_active") else sa.true()


def _summary(kind, row):
    """Build the reference list entry with its localized classification and key attributes."""
    _, _, classification = KINDS[kind]
    label = _choices(kind, classification).get(row[classification])
    info = [label] if label else []
    if kind == "combat":
        subtype = SUBTYPE_LABELS.get(row.get("technique_subtype"))
        if subtype:
            info.append(subtype)
        if row.get("rank"):
            info.append(f"Ранг {row['rank']}")
    return {"id": str(row["entry_id"]), "name": row["name"], "tags": info}


async def list_catalog(connection, user_id, kind, query, offset, category, sort):
    """Apply visibility before searching and paginating."""
    model, key, classification = KINDS[kind]
    column = getattr(model, classification)
    choices = _choices(kind, classification)
    columns = [key.label("entry_id"), model.name, column]
    if kind == "combat":
        columns.extend((model.rank, model.technique_subtype))
    statement = sa.select(*columns).where(await _visible(connection, user_id, kind), catalog_entry_available(kind, key))
    if category is not None:
        if category not in choices:
            return {"entries": [], "previous_offset": None, "next_offset": None, "categories": choices}
        statement = statement.where(column == category)
    order = model.name.desc() if sort == "desc" else model.name
    rows = await matching_rows(
        connection,
        statement.order_by(order, key),
        name_key(query),
        offset,
        PAGE_SIZE + 1,
        ranked=kind in {"item", "combat", "social"},
    )
    return {
        "entries": [_summary(kind, row) for row in rows[:PAGE_SIZE]],
        "previous_offset": max(0, offset - PAGE_SIZE) if offset else None,
        "next_offset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
        "categories": choices,
    }


def _fields(row, labels):
    """Serialize displayable row fields with labels in the supplied display order."""
    return [
        {
            "label": label,
            "value": str(row[field]),
            **({"numeric": True} if isinstance(row[field], (Decimal, float)) else {}),
        }
        for field, label in labels
        if row.get(field) is not None and row[field] != ""
    ]


async def catalog_entry(connection, actor, kind, identifier):
    """Return only player-facing rule text and values after rechecking visibility."""
    model, key, _ = KINDS[kind]
    statement = sa.select(model, key.label("entry_id")).where(
        key == identifier, await _visible(connection, actor.user_id, kind), catalog_entry_available(kind, key)
    )
    labels = ()
    if kind == "combat":
        statement = statement.outerjoin(
            db.StatType, model.chakra_control_stat_id == db.StatType.stat_type_id
        ).add_columns(db.StatType.name.label("control"))
        labels = (
            ("control", "Контроль чакры"),
            ("activation_chakra_cost", "Чакра при активации"),
            ("maintenance_chakra_cost", "Чакра за поддержание"),
            ("speed_label", "Скорость атаки"),
        )
    elif kind == "item":
        labels = (
            ("weight", "Вес"),
            ("price_ryo", "Стоимость, рё"),
            ("weapon_class", "Класс оружия"),
            ("armor_points", "Очки прочности"),
            ("capacity", "Вместимость"),
        )
    elif kind == "clan":
        statement = statement.outerjoin(db.Village, model.village_id == db.Village.village_id).add_columns(
            db.Village.name.label("village")
        )
        labels = (("village", "Деревня"),)
    row = (await connection.execute(statement)).mappings().one_or_none()
    if row is None:
        return None
    row = dict(row)
    if kind == "combat":
        row = normalize_combat_values(row)
        row["speed_label"] = ATTACK_SPEED_LABELS.get(row.get("attack_speed"))
    stages = row.get("stages") or ()
    mechanics = await visible_mechanics(connection, actor, kind, row)
    return {
        **_summary(kind, row),
        "description": row.get("description"),
        "bonuses": row.get("bonuses"),
        **({"hidden_mechanics": mechanics} if mechanics else {}),
        "fields": _fields(row, labels),
        "stages": [
            {"name": stage["name"], "description": stage["description"], "conditions": stage.get("conditions", [])}
            for stage in stages
        ],
    }
