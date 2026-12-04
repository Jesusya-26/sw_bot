"""Editable field descriptions derived from a character's authorized dossier."""

import re
from collections import Counter, defaultdict
from decimal import Decimal

from sw_bot.modules.catalogs.authors import author_name
from sw_bot.modules.inventory.grouping import group_inventory
from sw_bot.modules.inventory.modification_changes import CRAFT_TYPES, MODIFICATION_TYPES

FEATURE_TYPES = {
    "unique_talent": "Уникальный талант",
    "injury": "Травма",
    "seal": "Печать",
    "curse": "Проклятие",
    "blessing": "Благословение",
    "title": "Титул",
    "other": "Другое",
}
TECHNIQUE_STATES = {"known": "Изучена", "learning": "Изучается"}
LOCATIONS = {"carried": "С собой", "equipped": "Экипирован", "storage": "В хранилище"}
STAT_FIELDS = (
    ("base", "Базовое значение", "base_value"),
    ("bonus", "Постоянный бонус", "bonus_value"),
    ("temporary", "Временный бонус без снаряжения", "stored_temporary_value"),
)
BATTLE_FIELDS = {"wins": "Победы", "losses": "Поражения", "draws": "Ничьи"}
MISSION_FIELDS = {"success_count": "Успешные", "failure_count": "Проваленные"}
MISSION_RANKS = ("D", "C", "B", "A", "S")
MAX_COUNT = 2**31 - 1
MAX_IDENTIFIER = 2**63 - 1


def number(value):
    """Present exact decimal values without database padding."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return str(value)


def numeric(key, label, value, *, minimum=None, maximum=None, step="0.001", nullable=False, search_kind=None):
    """Describe a numeric control and preserve unknown values as blank inputs."""
    field = {"key": key, "label": label, "type": "number", "value": number(value), "step": step}
    if nullable:
        field["nullable"] = True
    if minimum is not None:
        field["min"] = minimum
    if maximum is not None:
        field["max"] = maximum
    if search_kind:
        field["search_kind"] = search_kind
    return field


def choice(key, label, value, labels, *, nullable=False):
    """Provide known choices as lossless strings, with an explicit optional value."""
    options = [{"value": str(code), "label": name} for code, name in labels.items()]
    if nullable:
        options.insert(0, {"value": "", "label": "Не указано"})
    return {
        "key": key,
        "label": label,
        "type": "choice",
        "value": number(value),
        "options": options,
        "nullable": nullable,
    }


def checkbox(key, label, value=False):
    """Describe an explicit boolean change."""
    return {"key": key, "label": label, "type": "boolean", "value": value}


def text_field(key, label, value, maximum, *, multiline=False, nullable=False):
    """Describe a bounded text field for an existing record or a draft."""
    return {
        "key": key,
        "label": label,
        "type": "textarea" if multiline else "text",
        "value": value or "",
        "max_length": maximum,
        "nullable": nullable,
    }


def stats_groups(rows):
    """Group normal dossier stats and show worn-item contributors alongside stored bonuses."""
    groups = []
    for row in rows:
        group = {
            "title": row["name"],
            "category": row["kind"],
            "fields": [
                numeric(
                    f"stat:{row['stat_type_id']}:{component}",
                    label,
                    row[column],
                    minimum=0 if component == "base" else None,
                    nullable=component != "base",
                )
                for component, label, column in STAT_FIELDS
            ],
        }
        sources = [f"{source['name']} ({number(source['value'])})" for source in row.get("equipment_sources", ())]
        if sources:
            group["description"] = "Бонусы экипировки · " + ", ".join(sources)
        groups.append(group)
    return groups


def stage_groups(data):
    """Offer the stages configured on each active element or genome."""
    return [
        {
            "title": row["name"],
            "fields": [
                {
                    "key": f"element:{row['element_id']}:stage",
                    "label": "Стадия",
                    "type": "choice",
                    "value": row["stage_code"] or "",
                    "options": [
                        {"value": stage["code"], "label": stage["name"], "description": stage["description"]}
                        for stage in row["stages"]
                    ],
                }
            ],
        }
        for row in (*data["elements"], *data["genomes"])
        if row["stages"]
    ]


def feature_fields(prefix, row):
    """Describe the same personal feature fields for additions and updates."""
    return [
        choice(f"{prefix}feature_type", "Тип", row.get("feature_type", "other"), FEATURE_TYPES),
        text_field(f"{prefix}name", "Название", row.get("name"), 256),
        text_field(f"{prefix}description", "Описание", row.get("description"), 10000, multiline=True),
    ]


def feature_groups(rows):
    """Omit inherited and retired features from editable controls."""
    return [
        {
            "title": row["name"],
            "fields": [
                *feature_fields(f"feature:{row['feature_id']}:", row),
                checkbox(f"feature:{row['feature_id']}:remove", "Снять особенность"),
            ],
        }
        for row in sorted(rows, key=lambda row: row.get("feature_id", 0))
        if not row.get("inherited") and row["is_active"]
    ]


def technique_groups(rows, section):
    """Describe the personal learning state without opening shared technique definitions."""
    groups = []
    for row in sorted(rows, key=lambda row: (row["name"].casefold(), row[f"{section}_technique_id"])):
        prefix = f"technique:{row[f'{section}_technique_id']}:"
        fields = []
        if row["status"] in TECHNIQUE_STATES:
            fields.append(choice(f"{prefix}status", "Состояние", row["status"], TECHNIQUE_STATES))
            if section == "combat":
                fields.append(
                    numeric(
                        f"{prefix}training_posts",
                        "Тренировочные посты",
                        row.get("training_posts"),
                        minimum=0,
                        maximum=MAX_COUNT,
                        step="1",
                        nullable=True,
                    )
                )
        fields.append(checkbox(f"{prefix}remove", "Убрать технику"))
        detail = [f"Ранг {row['rank']}"] if row.get("rank") else []
        if row["status"] == "sealed":
            detail.append("Запечатана")
        groups.append({"title": row["name"], "description": " · ".join(detail), "fields": fields})
    return groups


def statistics_groups(data, reputation):
    """Offer the battle counters and every mission rank, with unknown entries blank."""
    battle = next(iter(data["battles"]), {})
    missions = {row["mission_rank"]: row for row in data["missions"]}
    groups = [("Бои", "battle", battle, BATTLE_FIELDS)]
    groups.extend(
        (f"Миссии ранга {rank}", f"mission:{rank}", missions.get(rank, {}), MISSION_FIELDS) for rank in MISSION_RANKS
    )
    counters = [
        {
            "title": title,
            "fields": [
                numeric(
                    f"{prefix}:{key}", label, values.get(key), minimum=0, maximum=MAX_COUNT, step="1", nullable=True
                )
                for key, label in labels.items()
            ],
        }
        for title, prefix, values, labels in groups
    ]
    reputation_fields = [
        numeric(f"reputation:{row['village_id']}", row["name"], row["value"])
        for row in reputation
        if row["value"] is not None
    ]
    return counters + ([{"title": "Репутация", "fields": reputation_fields}] if reputation_fields else [])


def item_name(row):
    """Display the catalog name or the saved name of a specific owned item."""
    return row.get("custom_name") or row["name"]


def item_groups(rows, balance):
    """Describe concrete item fields and preserve special placement workflows."""
    groups = []
    if balance is not None:
        groups.append(
            {
                "title": "Кошелёк",
                "fields": [
                    numeric("wallet", "Баланс, рё", balance, minimum=0, maximum=MAX_IDENTIFIER, step="1"),
                ],
            }
        )
    by_id = {row["inventory_item_id"]: row for row in rows}

    def ancestry(row):
        """Collect parent containers while guarding against cycles in legacy inventory rows."""
        parents = []
        seen = {row["inventory_item_id"]}
        while (parent := row.get("parent_item_id")) in by_id and parent not in seen:
            row = by_id[parent]
            parents.append(parent)
            seen.add(parent)
        return parents, row.get("location") or "carried"

    placements = {identifier: ancestry(row) for identifier, row in by_id.items()}
    contents = defaultdict(Counter)
    for row in rows:
        contents[row.get("parent_item_id")][item_name(row)] += row["quantity"]

    candidates = {}
    for identifier, row in by_id.items():
        profile = row.get("container_profile") or {}
        if profile and profile.get("storage_kind") != "physical" or not (row.get("is_container") or profile):
            continue
        ancestors, location = placements[identifier]
        path = [LOCATIONS.get(location, "С собой"), *(item_name(by_id[key]) for key in reversed(ancestors))]
        candidates[identifier] = (item_name(row), " → ".join(path))
    repeated = Counter(candidates.values())
    ordinal = Counter()
    containers = {}
    for identifier, candidate in candidates.items():
        name, path = candidate
        ordinal[candidate] += 1
        label = f"{name} · {path}"
        if repeated[candidate] > 1:
            label += f" · экземпляр {ordinal[candidate]}"
        preview = ", ".join(
            f"{title} × {number(quantity)}" for title, quantity in list(contents[identifier].items())[:2]
        )
        containers[identifier] = f"{label} · {preview}" if preview else f"{label} · пусто"

    bundles = {}
    for stack in group_inventory(rows):
        instances = stack["_instance_ids"]
        if len(instances) > 1:
            for identifier in instances:
                bundles[identifier] = {"key": str(instances[0]), "quantity": number(stack["quantity"])}
    for identifier, row in by_id.items():
        _, location = placements[identifier]
        parent = row.get("parent_item_id")
        allowed = {
            key: label
            for key, label in containers.items()
            if key != identifier and identifier not in placements[key][0]
        }
        group = _item_group(row, allowed)
        groups.append(
            {
                **group,
                "item_id": str(identifier),
                "parent_id": str(parent) if parent in by_id else None,
                "category": location,
                "bundle": bundles.get(identifier),
                "instance_label": containers.get(identifier),
            }
        )
    return groups


def _item_group(row, containers):
    """Build fields for an existing inventory row according to its placement and quantity."""
    identifier = row["inventory_item_id"]
    prefix = f"item:{identifier}:"
    placement = row["placement_kind"]
    fields = [numeric(f"{prefix}quantity", "Количество", row["quantity"], minimum=0)]
    description = []
    if placement == "stored":
        location = choice(f"{prefix}location", "Место хранения", row["location"], LOCATIONS, nullable=True)
        location["options"][0]["label"] = "В контейнере"
        current = row["parent_item_id"]
        container = choice(f"{prefix}parent_item_id", "Контейнер", current, containers, nullable=True)
        container["options"][0]["label"] = "Без контейнера"
        fields.extend((location, container))
        if row.get("is_puppet") or row.get("is_deployed"):
            fields.append(checkbox(f"{prefix}is_deployed", "Развёрнут", row["is_deployed"]))
        if not any(
            row.get(field)
            for field in (
                "modifications",
                "sealing_profile",
                "mount_host",
                "sealed_technique",
                "installation",
                "puppet_assembly",
                "remains",
            )
        ):
            fields.append(
                numeric(
                    f"{prefix}item_template_id",
                    "Заменить предмет по справочнику",
                    row["item_template_id"],
                    minimum=1,
                    maximum=MAX_IDENTIFIER,
                    step="1",
                    search_kind="item",
                )
                | {"selection_label": item_name(row)}
            )
    else:
        description.append("Установлен" if placement == "mounted" else "Запечатан")
    if filling := row.get("sealed_technique"):
        description.append("Техника внутри · " + filling["technique"]["name"])
        fields.extend(
            {**field, "subgroup": "Запечатанная техника", "subgroup_id": prefix + "filling", "expanded": True}
            for field in _filling_fields(prefix, filling)
        )
    modifications = row.get("modifications", ())
    legacy_seals = _legacy_seal_notes(row, modifications)
    modifications_summary = [
        summary
        for mod in modifications
        if mod["item_modification_id"] not in legacy_seals and (summary := _modification_summary(mod, item_name(row)))
    ]
    if modifications_summary:
        description.append(", ".join(modifications_summary[:2]))
    fields.extend(_modification_fields(prefix, modifications, legacy_seals))
    return {"title": item_name(row), "description": " · ".join(description), "fields": fields}


def _modification_summary(row, item_title=""):
    """Build the visible summary for an applied seal, poison, or other modification."""
    if row["modification_type"] == "seal":
        return "Печать · " + row["name"]
    if row["modification_type"] != "poison":
        return row["name"]
    name = (row.get("properties") or {}).get("poison_name") or row["name"]
    has_specific_name = name and name.casefold() != "яд"
    title = item_title.casefold()
    if "ядом" in title.split() or (has_specific_name and name.casefold() in title):
        return ""
    return f"Покрытие ядом · {name}" if has_specific_name else "Покрытие ядом"


def _modification_owner_fields(key, row):
    """Expose the character ID and stat value used for the modification's technique owner."""
    return (
        numeric(
            key + "technique_owner_character_id",
            "Владелец техники",
            row.get("technique_owner_character_id"),
            minimum=1,
            maximum=MAX_IDENTIFIER,
            step="1",
            search_kind="author",
        )
        | {"selection_label": row.get("technique_owner_name")},
        numeric(
            key + "technique_owner_ninjutsu",
            "Ниндзюцу владельца",
            row.get("technique_owner_ninjutsu"),
            minimum=0,
            maximum=10_000_000,
        ),
    )


def _legacy_seal_notes(row, modifications):
    """Recognize importer-generated mirrors even if the linked filling was later corrected."""
    if not row.get("sealed_technique"):
        return set()
    notes = set()
    for mod in modifications:
        if mod["modification_type"] != "seal":
            continue
        source = re.fullmatch(r"запечатанной техникой\s*«([^»]+)»", (mod.get("description") or "").strip(), re.I)
        if source and source.group(1).casefold() == mod["name"].casefold():
            notes.add(mod["item_modification_id"])
    return notes


def _modification_fields(prefix, modifications, legacy_seals):
    """Provide one compact group per current modification and a blank addition."""
    for row in modifications:
        key = f"{prefix}mod_{row['item_modification_id']}_"
        title = row["name"]
        kind = row["modification_type"]
        label = "Ремесленная техника" if kind in CRAFT_TYPES else MODIFICATION_TYPES.get(kind, "Модификация")
        if row["item_modification_id"] in legacy_seals:
            label = "Отметка из старого досье"
        label = _modification_summary(row) if kind == "poison" else label + " · " + title
        ownership = _modification_owner_fields(key, row) if kind in CRAFT_TYPES else ()
        for field in (
            text_field(key + "name", "Название", title, 256),
            text_field(key + "description", "Описание", row["description"], 8000, multiline=True),
            *ownership,
            checkbox(key + "remove", "Снять модификацию"),
        ):
            yield {**field, "subgroup": label, "subgroup_id": key}
    key = prefix + "mod_new_"
    for field in (
        choice(key + "kind", "Вид модификации", None, MODIFICATION_TYPES, nullable=True),
        text_field(key + "name", "Название", None, 256, nullable=True),
        text_field(key + "description", "Описание", None, 8000, multiline=True, nullable=True),
        *(
            {**field, "depends_on": key + "kind", "visible_when": sorted(CRAFT_TYPES)}
            for field in _modification_owner_fields(key, {})
        ),
    ):
        yield {**field, "subgroup": "Добавить модификацию", "subgroup_id": key}


def _filling_fields(prefix, filling):
    """Expose the preparation fields supported by an active technique filling."""
    fields = [
        numeric(
            f"{prefix}technique_id",
            "Техника внутри",
            filling["technique_id"],
            minimum=1,
            maximum=MAX_IDENTIFIER,
            step="1",
            search_kind="sealed-payload",
        )
        | {"selection_label": filling["technique"]["name"], "hint": "Техника, которую выпустит носитель."},
        numeric(
            f"{prefix}sealing_technique_id",
            "Техника запечатывания",
            filling["sealing_technique_id"],
            minimum=1,
            maximum=MAX_IDENTIFIER,
            step="1",
            search_kind="sealing-operation",
        )
        | {
            "selection_label": (filling.get("sealing_technique") or {}).get("name", ""),
            "hint": "Техника, которой запечатали содержимое.",
        },
    ]
    for stem, author, stat in (
        ("technique_owner", "Владелец техники", "Ниндзюцу владельца техники"),
        ("sealed_by", "Кто запечатал", "Ниндзюцу создателя печати"),
    ):
        saved_author = filling[f"{stem}_character_id"]
        name = filling.get(f"{stem}_name") or author_name(filling.get(f"{stem}_label"))
        required = stem == "sealed_by" and filling.get("is_artisan_prepared") and not filling.get("sealed_by_label")
        fields.extend(
            [
                numeric(
                    f"{prefix}{stem}_character_id",
                    author,
                    saved_author,
                    minimum=1,
                    maximum=MAX_IDENTIFIER,
                    step="1",
                    nullable=not required,
                    search_kind="author",
                )
                | {"selection_label": name},
                numeric(f"{prefix}{stem}_ninjutsu", stat, filling[f"{stem}_ninjutsu"], minimum=0, nullable=True),
            ]
        )
    return fields
