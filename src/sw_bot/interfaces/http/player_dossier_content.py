"""Project character data into readable sections for the player cabinet."""

from collections.abc import Mapping
from decimal import Decimal
from json import dumps

from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.inventory_display import (
    group_inventory,
    inventory_technique_contents,
    inventory_techniques,
    inventory_usage_text,
    item_display_name,
    load_fraction,
    technique_reference_name,
)
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.modules.catalogs.element_controls import technique_control_label
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS, TYPE_LABELS
from sw_bot.modules.characters.profile_links import first_origin_post
from sw_bot.modules.characters.stat_groups import stat_group
from sw_bot.modules.dossiers.editing import STAT_LABELS
from sw_bot.modules.inventory.loads import annotate_inventory_usage

PROFILE_FIELDS = (
    "name",
    "age",
    "height_cm",
    "weight_kg",
    "biography",
    "notes",
    "questionnaire_url",
    "village",
    "rank",
    "clan",
)


def dossier_profile(source: dict) -> dict:
    """Expose display labels and editable values without foreign keys or internal data."""
    result = {key: source.get(key) for key in PROFILE_FIELDS}
    for key in ("height_cm", "weight_kg"):
        if result[key] is not None:
            result[key] = str(result[key])
    origin_post = first_origin_post(source.get("origin_post_urls"))
    result["origin_post_urls"] = [origin_post] if origin_post else []
    return result


def display(value):
    """Serialize a visible field, preserving decimal precision."""
    if isinstance(value, Decimal):
        formatted = format(value, "f")
        return formatted.rstrip("0").rstrip(".") if "." in formatted else formatted
    if isinstance(value, Mapping):
        value = value.get("custom_name") or value.get("name") or value.get("code")
    if isinstance(value, str):
        return VALUE_LABELS.get(value, value)
    return str(value) if value is not None else ""


def _group(title, entries=(), text=None):
    """Keep zeroes visible and omit missing values from a group."""
    result = {
        "title": title,
        "entries": [
            {
                "label": label,
                "value": display(value),
                **({"numeric": True} if isinstance(value, (Decimal, float)) and value % 1 else {}),
            }
            for label, value in entries
            if value is not None and value != ""
        ],
    }
    if text:
        result["text"] = str(text)
    return result


def _fields(row, fields):
    """Select only the displayable fields identified by the caller."""
    return [(label, row.get(field)) for field, label in fields]


def _overview(sections):
    """Show profile data even when a saved cover uses fewer fields."""
    profile = sections.get("profile") or {}
    facts = _group(
        "Профиль",
        _fields(
            profile,
            (
                ("village", "Деревня"),
                ("rank", "Ранг"),
                ("clan", "Клан"),
                ("age", "Возраст"),
                ("height_cm", "Рост, см"),
                ("weight_kg", "Вес, кг"),
            ),
        ),
    )
    facts["category"] = "profile"
    links = [
        ("Анкета", "Открыть анкету", profile.get("questionnaire_url")),
        ("Происхождение", "Открыть пост", first_origin_post(profile.get("origin_post_urls"))),
    ]
    facts["entries"].extend({"label": label, "value": value, "href": url} for label, value, url in links if url)
    development = sections.get("development") or {}
    groups = [facts] if facts["entries"] else []
    groups.extend(
        {
            **_group(
                label,
                text=" · ".join(
                    f"{display(row)} ({row['stage_name']})" if row.get("stage_name") else display(row)
                    for row in development[key]
                ),
            ),
            "category": "development",
            "key": key,
        }
        for key, label in (("classes", "Классы"), ("elements", "Стихии"), ("genomes", "Геномы"))
        if development.get(key)
    )
    groups.extend(
        _group(label, text=profile[field])
        for field, label in (
            ("biography", "Биография"),
            ("notes", "Заметки"),
        )
        if profile.get(field)
    )
    return groups


def _stats(sections):
    """Present calculated totals and equipment sources alongside base values."""
    groups = []
    for stat in sections.get("stats", ()):
        group = _group(
            stat.get("name") or STAT_LABELS.get(stat.get("code"), "Характеристика"),
            [
                ("Базовое значение", stat.get("base_value")),
                ("Постоянный бонус", stat.get("bonus_value") or None),
                ("Временный бонус", stat.get("stored_temporary_value", stat.get("temporary_value")) or None),
            ],
        )
        group["entries"].extend(
            {
                "label": source["name"],
                "value": ("+" if source["value"] > 0 else "") + display(source["value"]),
                **({"numeric": True} if source["value"] % 1 else {}),
            }
            for source in stat.get("equipment_sources", ())
        )
        group["category"] = stat_group(stat)
        total = stat.get("total_value")
        base = stat.get("base_value")
        if total is None and base is not None:
            temporary = stat.get("temporary_value")
            if temporary is None:
                temporary = (stat.get("stored_temporary_value") or 0) + (stat.get("equipment_temporary_value") or 0)
            total = base + (stat.get("bonus_value") or 0) + temporary
        group["summary"] = display(total)
        groups.append(group)
    return groups


def _techniques(sections, kind):
    """Preserve the catalog description and data recorded for this character."""
    source = sections.get("techniques") or {}
    rows = source.get(kind, ()) if isinstance(source, Mapping) else [r for r in source if r.get("kind") == kind]
    groups = []
    for row in sorted(rows, key=rank_order):
        if (row.get("learning_status") or row.get("status")) not in (None, "known"):
            continue
        catalog = row.get("catalog_entry") or {}
        data = {**row, **{key: value for key, value in catalog.items() if value is not None}}
        control = technique_control_label(data)
        fields = [
            ("Ранг", data.get("rank")),
            ("Тренировочные посты", data.get("training_posts", data.get("training_posts_count"))),
            ("Тип", TYPE_LABELS.get(data.get("technique_type"), data.get("technique_type"))),
            ("Подтип", SUBTYPE_LABELS.get(data.get("technique_subtype"), data.get("technique_subtype"))),
            ("Скорость атаки", ATTACK_SPEED_LABELS.get(data.get("attack_speed"))),
            *_fields(
                data,
                (
                    ("category", "Категория"),
                    ("required_class_name", "Класс"),
                    ("activation_chakra_cost", "Чакра на активацию"),
                    ("maintenance_chakra_cost", "Чакра на поддержание"),
                    ("charisma_required", "Харизма"),
                ),
            ),
        ]
        if control:
            fields.append(("Контроль чакры", control))
        groups.append(_group(display(row), fields, data.get("description")))
    return groups


def _equipment(sections):
    """Show equivalent stacks together and keep each nested item under its actual parent."""
    wallet = sections.get("wallet") or {}
    items = group_inventory(sections.get("inventory") or [])
    load = annotate_inventory_usage(items)
    by_id = {row["inventory_item_id"]: index for index, row in enumerate(items) if row.get("inventory_item_id")}
    children = [[] for _ in items]
    roots = []
    for index, item in enumerate(items):
        parent = by_id.get(item.get("parent_item_id"))
        if parent is None:
            roots.append(index)
        else:
            children[parent].append(index)
    groups = []
    if wallet:
        balances = [
            ("При себе · рё", wallet.get("balance_ryo")),
            ("В хранилище · рё", wallet.get("storage_balance_ryo")),
        ]
        groups.append({**_group("Кошелёк", balances), "category": "wallet"})
    groups.append({"category": "carried_load", "summary": load_fraction(load["carried"], Decimal(100))})
    visited = set()

    def branch(index, depth=0):
        """Project one nested inventory item and avoid revisiting descendants."""
        visited.add(index)
        row = items[index]
        projection = _equipment_item(row)
        if depth < 50:
            projection["children"] = _combine_rows(
                branch(child, depth + 1) for child in children[index] if child not in visited
            )
        return projection

    tree = []
    for index in [*roots, *range(len(items))]:
        if index not in visited:
            tree.append({**branch(index), "category": items[index].get("location") or "other"})
    return groups + _combine_rows(tree)


def _combine_rows(rows):
    """Combine indistinguishable displays without modifying inventory records."""
    result, by_signature = [], {}
    for row in rows:
        if not row["summary"]:
            result.append(row)
            continue
        signature = dumps({key: value for key, value in row.items() if key != "summary"}, sort_keys=True)
        previous = by_signature.get(signature)
        if previous is None:
            by_signature[signature] = row
            result.append(row)
            continue
        previous["summary"] = display(Decimal(previous["summary"]) + Decimal(row["summary"]))
        if previous.get("children"):
            previous["per_item"] = True
    return result


def _equipment_item(row):
    """Keep modifications and mounted payloads recognizable even in a collapsed row."""
    title = item_display_name(row)
    modifications = [
        (mod.get("properties") or {}).get("poison_name") or display(mod) or display(mod.get("modification_type"))
        for mod in row.get("modifications") or ()
    ]
    modifications.extend(
        technique_reference_name(entry.reference) for entry in inventory_techniques(row) if entry.kind != "storage"
    )
    sealed_feature = (row.get("sealed_technique") or {}).get("source_feature_name")
    if sealed_feature:
        modifications.append(sealed_feature)
    description = "\n".join(
        part for part in (row.get("description"), *inventory_technique_contents(row, descriptions=True)) if part
    )
    return {
        **_group(
            title,
            [
                *_fields(row, (("weight", "Вес единицы"), ("armor_points", "Очки брони"), ("durability", "Прочность"))),
                ("Вместимость", inventory_usage_text(row)),
                ("Состояние", row.get("condition")),
                ("Позиция", row.get("equipment_slot")),
            ],
            description,
        ),
        "summary": display(row.get("quantity")),
        "modifiers": list(dict.fromkeys(value for value in modifications if value)),
    }


def _statistics(sections):
    """Project the character's team, mission, and battle history."""
    data = sections.get("statistics") or {}
    groups = []
    if sections.get("reputation"):
        groups.append(
            {
                **_group(
                    "Репутация", [(display(row), display(row.get("value")) or "—") for row in sections["reputation"]]
                ),
                "category": "reputation",
            }
        )
    for team in data.get("teams", ()):
        groups.append(
            {
                **_group(display(team)),
                "category": "teams",
                "role": team.get("role"),
                "members": [{"name": member["name"], "role": member.get("role")} for member in team.get("members", ())],
            }
        )
    if battle := data.get("battles"):
        for row in [battle] if isinstance(battle, Mapping) else battle:
            groups.append(
                {
                    **_group(
                        "Бои",
                        [
                            (label, display(row.get(key)) or "—")
                            for key, label in (("wins", "Победы"), ("losses", "Поражения"), ("draws", "Ничьи"))
                        ],
                    ),
                    "category": "battles",
                }
            )
    missions = data.get("missions") or ()
    for row in sorted(missions, key=lambda item: rank_order({"rank": item.get("mission_rank") or item.get("rank")})):
        groups.append(
            {
                **_group(
                    display(row.get("mission_rank") or row.get("rank")) or "—",
                    [
                        ("Выполнено", display(row.get("success_count", row.get("successes"))) or "—"),
                        ("Провалено", display(row.get("failure_count", row.get("failures"))) or "—"),
                    ],
                ),
                "category": "missions",
            }
        )
    return groups


def _features(sections):
    """Present the active features that belong in the dossier."""
    return [
        _group(display(row), text=row.get("description"))
        for row in sections.get("features", ())
        if row.get("is_active") is not False
    ]


def dossier_sections(sections):
    """Return named cards and their fields without exposing internal references."""
    groups = {
        "overview": _overview(sections),
        "equipment": _equipment(sections),
        "combat": _techniques(sections, "combat"),
        "social": _techniques(sections, "social"),
        "stats": _stats(sections),
        "statistics": _statistics(sections),
        "features": _features(sections),
    }
    return [{"key": key, "title": title, "groups": groups[key]} for key, title in DOSSIER_CATEGORIES.items()]
