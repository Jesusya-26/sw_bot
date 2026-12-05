"""Compact player-facing dossier categories, independent of Telegram delivery."""

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.inventory_display import (
    group_inventory,
    inventory_burden_text,
    inventory_carried_heading,
    inventory_item_notes,
    inventory_technique_contents,
    inventory_usage_text,
    is_technique_modification,
    item_display_name,
    modification_author,
    sealed_technique_usage_text,
)
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.interfaces.telegram.social_technique_display import render_social_technique
from sw_bot.interfaces.telegram.style import StyledText, card, card_blocks, join_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_controls import control_stat_label, technique_control_label
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS, normalize_combat_values
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS, TYPE_LABELS
from sw_bot.modules.characters.profile_links import first_origin_post
from sw_bot.modules.dossiers.editing import STAT_LABELS
from sw_bot.modules.inventory.loads import annotate_inventory_usage
from sw_bot.shared.text import uppercase_initial

DOSSIER_CATEGORIES = {
    "overview": copy_text("dossier_view.text_01"),
    "equipment": copy_text("dossier_view.text_02"),
    "combat": copy_text("dossier_view.text_03"),
    "social": copy_text("dossier_view.text_04"),
    "stats": copy_text("dossier_view.text_05"),
    "statistics": copy_text("dossier_view.text_06"),
    "features": copy_text("dossier_view.text_07"),
}


def _number(value: Any) -> Decimal | None:
    """Display a numeric dossier value without losing significant decimal digits."""
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def _text(value: Any) -> str:
    """Render an optional value using the dossier placeholder when empty."""
    if value is None or value == "":
        return copy_text("dossier_view._text.text_01")
    if isinstance(value, Decimal):
        return format(value, "f").rstrip("0").rstrip(".") if value % 1 else str(int(value))
    return VALUE_LABELS.get(value, value) if isinstance(value, str) else str(value)


def _first(row: Mapping, *keys: str) -> Any:
    """Return the first available value among the supported field names."""
    return next((row[key] for key in keys if row.get(key) is not None), None)


def _rows(value: Any) -> list[Mapping]:
    """Return the section rows from the supplied dossier payload."""
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, (list, tuple)) else []


def _name(value: Any) -> str:
    """Extract the display name from a named record or a plain value."""
    text = _text(_first(value, "custom_name", "name", "code")) if isinstance(value, Mapping) else _text(value)
    return normalize_name(text)


def _names(value: Any) -> str:
    """Join the display names of all rows in a compact list."""
    if not isinstance(value, (list, tuple)):
        return _name(value)
    return ", ".join(
        _name(row)
        + (
            copy_text("dossier_view._names.text_01")
            if isinstance(row, Mapping) and row.get("is_active") is False
            else ""
        )
        for row in value
    ) or copy_text("dossier_view._text.text_01")


def _overview(sections: Mapping, *, presentation=False) -> list[str]:
    """Present identity, lineage and profile information for the selected character."""
    profile = sections.get("profile") or {}
    labels = (
        ("name", copy_text("dossier_view._overview.text_01")),
        ("village", copy_text("dossier_view._overview.text_02")),
        ("rank", copy_text("dossier_view._overview.text_03")),
        ("age", copy_text("dossier_view._overview.text_04")),
        ("height_cm", copy_text("dossier_view._overview.text_05")),
        ("weight_kg", copy_text("dossier_view._overview.text_06")),
        ("clan", copy_text("display_values.text_38")),
        ("questionnaire_url", copy_text("dossier_view._overview.text_08")),
        ("notes", copy_text("dossier_view._overview.text_09")),
    )
    sensitive_labels = {"clan", "notes"}
    lines = [
        f"{label}: {(_name(profile[key]) if key in ('name', 'village', 'rank', 'clan') else _text(profile[key]))}"
        for key, label in labels
        if profile.get(key) not in (None, "") and (not presentation or key not in sensitive_labels)
    ]
    if origin_post := first_origin_post(profile.get("origin_post_urls")):
        lines.append(f"{copy_text('dossier_view._overview.text_10')} {origin_post}")
    development = sections.get("development") or {}
    genomes = list(development.get("genomes") or [])
    elements = []
    for element in development.get("elements") or []:
        if isinstance(element, Mapping) and (element.get("kind") == "kekkei_genkai" or element.get("is_dojutsu")):
            if not any(_name(genome) == _name(element) for genome in genomes):
                genomes.append(element)
        else:
            elements.append(element)
    details = [
        f"{label}: {_name(profile[key]) if key == 'clan' else _text(profile[key])}"
        for key, label in labels
        if presentation and key in sensitive_labels and profile.get(key) not in (None, "")
    ]
    details.extend(
        (
            copy_text("dossier_view._overview.text_11", value=_names(development.get("classes"))),
            copy_text("dossier_view._overview.text_12", value=_names(elements)),
        )
    )
    genome_text = ", ".join(
        _name(genome)
        + (
            f" ({genome.get('stage_name') or genome.get('stage') or genome.get('stage_code')})"
            if isinstance(genome, Mapping)
            and (genome.get("stage_name") or genome.get("stage") or genome.get("stage_code"))
            else ""
        )
        for genome in genomes
    )
    details.append(copy_text("dossier_view._overview.text_13", value=genome_text or "—"))
    body = "\n".join(details)
    return [*lines, "", StyledText(body, spoiler_spans=[(0, len(body))]) if presentation else body]


def _features(sections: Mapping) -> list[str]:
    """Group personal and inherited features while retaining complete descriptions."""
    groups = defaultdict(list)
    for feature in _rows(sections.get("features")):
        suffix = copy_text("dossier_view._features.text_01") if feature.get("is_active") is False else ""
        text = f"• {_name(feature)}{suffix}"
        if feature.get("description"):
            text += f"\n{uppercase_initial(str(feature['description']))}"
        kind = "clan" if feature.get("origin_kind") == "clan" else feature.get("feature_type")
        if kind not in {"unique_talent", "injury", "clan"}:
            kind = "other"
        groups[kind].append(text)
    lines = []
    for kind, heading in (
        ("unique_talent", copy_text("dossier_view._features.text_02")),
        ("injury", copy_text("dossier_view._features.text_03")),
        ("clan", copy_text("dossier_view._features.text_04")),
        ("other", copy_text("dossier_view._features.text_05")),
    ):
        if groups[kind]:
            lines.append(f"{heading}:\n\n" + "\n\n".join(groups[kind]))
    return ["\n\n".join(lines)] if lines else []


def _techniques(sections: Mapping, category: str) -> list[str]:
    """Render learned techniques in rank order with category-specific metadata."""
    techniques = sections.get("techniques")
    entries = (
        _rows(techniques.get(category))
        if isinstance(techniques, Mapping)
        else [row for row in _rows(techniques) if row.get("kind") == category]
    )
    lines = []
    for entry in sorted(entries, key=rank_order):
        catalog = entry.get("catalog_entry") or {}
        rank = entry.get("rank") or catalog.get("rank")
        title = f"• {_name(entry)}" + (f" [{rank}]" if rank else "")
        text = title
        description = entry.get("description") or catalog.get("description")
        if category == "combat":
            text += "\n" + "\n".join(_combat_details(entry, description))
        else:
            text = render_social_technique(entry, title=text)
        if _first(entry, "status", "learning_status") == "learning":
            progress = _first(entry, "training_posts", "training_posts_count")
            text = join_text(
                (
                    text,
                    (
                        copy_text("dossier_view._techniques.text_01", value=_text(progress))
                        if progress is not None
                        else copy_text("dossier_view._techniques.text_02")
                    ),
                )
            )
        # Catalog names can contain punctuation; their identity determines emphasis.
        text = StyledText(
            text,
            bold_spans=(*getattr(text, "bold_spans", ()), (2, len(title))),
            literal_spans=(*getattr(text, "literal_spans", ()), (0, len(title))),
        )
        lines.append(text)
    return lines


def _combat_details(entry: Mapping, description: str | None) -> list[str]:
    """Combine recorded classification with catalog mechanics and unchanged source prose."""
    catalog = entry.get("catalog_entry") or {}
    mechanics = normalize_combat_values(
        {**entry, **{key: value for key, value in catalog.items() if value is not None}}
    )

    def value(key: str) -> Any:
        """Read a technique field using resolved catalog data when present."""
        return mechanics.get(key)

    specific = TYPE_LABELS.get(value("technique_type"), value("technique_type"))
    subtype = SUBTYPE_LABELS.get(value("technique_subtype"), value("technique_subtype"))
    if subtype:
        specific = f"{specific or 'не указано'} ({subtype})"
    classification = list(dict.fromkeys(_text(part) for part in (value("category"), specific) if part))
    control = _text(technique_control_label(mechanics))
    lines = [
        copy_text(
            "dossier_view._combat_details.text_01", value=" · ".join(classification) if classification else "не указано"
        ),
        copy_text(
            "dossier_view._combat_details.text_02",
            value=uppercase_initial(str(description)) if description else _text(description),
        ),
        copy_text("dossier_view._combat_details.text_03", control=control),
        copy_text(
            "dossier_view._combat_details.text_04",
            value=_text(value("activation_chakra_cost")),
            value_2=_text(value("maintenance_chakra_cost")),
        ),
    ]
    if value("technique_type") == "attack":
        lines.append(
            copy_text(
                "dossier_view._combat_details.text_05",
                value=ATTACK_SPEED_LABELS.get(value("attack_speed"), "не указана"),
            )
        )
    states = {
        "found": copy_text("dossier_view._combat_details.text_06"),
        "missing": copy_text("dossier_view._combat_details.text_07"),
        "ambiguous": copy_text("dossier_view._combat_details.text_08"),
    }
    if entry.get("catalog_status") in states:
        lines.append(states[entry["catalog_status"]])
    return lines


def _signed(value: Any) -> str:
    """Format a stat delta with an explicit sign."""
    number = _number(value)
    return ("+" if number > 0 else "−") + _text(abs(number)) if number is not None else _text(value)


def _stats(sections: Mapping) -> list[str]:
    """Render base, permanent and temporary stat values by game category."""
    groups = defaultdict(list)
    for stat in _rows(sections.get("stats")):
        groups[_stat_group(stat)].append(_stat_line(stat))
    lines = []
    for heading in (
        copy_text("dossier_view._stats.text_01"),
        copy_text("dossier_view._stats.text_02"),
        copy_text("display_values.text_22"),
        copy_text("dossier_view._stats.text_04"),
    ):
        if groups[heading]:
            if lines:
                lines.append("")
            lines.extend((f"{heading}:", *groups[heading]))
    if any("(" in line for line in lines):
        lines.extend(("", copy_text("dossier_view._stats.text_05")))
    return lines


def _stat_group(stat: Mapping) -> str:
    """Use catalog codes or exact labels to keep imported and accepted stats together."""
    code = stat.get("code") or next((key for key, label in STAT_LABELS.items() if label == stat.get("name")), "")
    if code in {"chakra", "charisma", "agility", "perception", "intelligence"}:
        return copy_text("dossier_view._stats.text_01")
    if code in {"ninjutsu", "taijutsu", "genjutsu", "kenjutsu", "endurance"}:
        return copy_text("dossier_view._stats.text_02")
    return (
        copy_text("display_values.text_22")
        if stat.get("kind") == "chakra_control" or code.endswith("_control")
        else copy_text("dossier_view._stats.text_04")
    )


def _stat_line(stat: Mapping) -> str:
    """Show all known components and calculate a total only when none are missing."""
    name = (
        control_stat_label(stat)
        or stat.get("name")
        or STAT_LABELS.get(stat.get("code"), stat.get("code") or copy_text("dossier_view._stat_line.text_01"))
    )
    parts = []
    bonus = _first(stat, "bonus", "bonus_value")
    temporary = _first(stat, "temporary", "temporary_value")
    if bonus is not None and _number(bonus) != 0:
        parts.append(_signed(bonus))
    sources = _rows(stat.get("equipment_sources"))
    if temporary is not None and (_number(temporary) != 0 or sources):
        shown = "0" if _number(temporary) == 0 else _signed(temporary)
        parts.append(copy_text("dossier_view._stat_line.text_02", shown=shown))
    elif temporary is None and sources:
        equipment = _number(stat.get("equipment_temporary_value"))
        if equipment is not None:
            shown = "0" if equipment == 0 else _signed(equipment)
            parts.append(copy_text("dossier_view._stat_line.text_03", shown=shown))
    suffix = f" ({'; '.join(parts)})" if parts else ""
    base = _first(stat, "base", "base_value")
    components = [_number(component) for component in (base, bonus, temporary)]
    total = f" = {_text(sum(components))}" if parts and all(value is not None for value in components) else ""
    line = f"• {name}: {_text(base)}{suffix}{total}"
    if sources:
        line += "".join(f"\n  ↳ {_name(source)} ({_signed(source['value'])})" for source in sources)
    return StyledText(line, bold_spans=[(2, 2 + len(name) + 1)], literal_spans=[(0, len(line))])


def _total_weight(item: Mapping) -> Decimal | None:
    """Calculate the displayed stack weight from quantity and unit weight."""
    weight = _number(item.get("weight"))
    quantity = _number(item.get("quantity"))
    return weight * quantity if weight is not None and quantity is not None else None


def _item_notes(item: Mapping) -> list[str]:
    """Keep submitted annotations, avoiding repeated item and catalog descriptions."""
    # Each recorded modification and sealing annotation remains independently optional.
    # pylint: disable=too-many-branches
    name = item_display_name(item)
    notes = []
    for modification in _rows(item.get("modifications")):
        modification_name = _name(modification)
        if modification.get("modification_type") == "poison":
            poison = _poison_note(item, modification)
            if poison:
                notes.append(f"↳ {poison}")
        elif is_technique_modification(item, modification):
            pass
        elif modification_name not in name:
            notes.append(f"↳ {modification_name}")
        author = modification_author(modification)
        if (
            author
            and not is_technique_modification(item, modification)
            and not any(str(author) in note for note in notes)
        ):
            notes.append(copy_text("dossier_view._item_notes.text_01", author=author))
    for field, label in (
        ("weapon_class", copy_text("display_names.text_02")),
        ("armor_points", copy_text("display_names.text_03")),
    ):
        if item.get(field) is not None and not any(note.strip().startswith(label + ":") for note in notes):
            notes.append(f"{label}: {_text(item[field])}")
    return inventory_item_notes(item, list(dict.fromkeys(note.strip() for note in notes if note.strip())))


def _poison_note(item: Mapping, modification: Mapping) -> str | None:
    """Show a recorded poison variant without repeating one already named on the item."""
    name = item_display_name(item)
    if re.search(r"\bс\s+[^,\n]+\s+ядом\b", name, flags=re.IGNORECASE):
        return None
    properties = modification.get("properties") or {}
    variant = _first(properties, "poison_name", "poison_type") or (
        item.get("modifier_name") if item.get("modifier_kind") == "poison" else None
    )
    if not variant and _name(modification).casefold() != "яд":
        variant = _name(modification)
    return _name(variant) if variant else copy_text("dossier_view._poison_note.text_01")


def _inventory_locations(items):
    """Index inventory rows by location and their resolved historical parent."""
    keys = {
        _first(item, "inventory_item_id", "key"): index
        for index, item in enumerate(items)
        if _first(item, "inventory_item_id", "key") is not None
    }
    children = defaultdict(list)
    roots = defaultdict(list)
    for index, item in enumerate(items):
        parent = keys.get(_first(item, "parent_item_id", "parent_key"))
        if parent is not None:
            children[parent].append(index)
        else:
            roots[item.get("location")].append(index)
    return roots, children


def _inventory(items: Sequence[Mapping], owner_lines=None, *, item_lines=None) -> list[str]:
    """Render inventory roots by location and nested contents by their actual parent."""
    items = group_inventory(items)
    summary = annotate_inventory_usage(items)
    roots, children = _inventory_locations(items)
    lines, visited = [], set()

    def append(index: int, depth: int = 0) -> None:
        """Collect one displayable inventory branch under the selected location."""
        if index in visited:
            return
        visited.add(index)
        item = items[index]
        indent = "  " * min(depth, 10)
        total = _total_weight(item)
        suffix = f" ({_text(total)})" if total is not None else ""
        usage = inventory_usage_text(item)
        filling = bool(item.get("sealed_technique"))
        if item_lines is not None:
            item_lines[len(lines)] = tuple(item["_instance_ids"])
        lines.append(
            f"{indent}• {item_display_name(item)} ×{_text(item.get('quantity'))}{suffix}"
            + (f" — {usage}" if usage and not children[index] and not filling else "")
        )
        lines.extend(f"{indent}  {note}" for note in _item_notes(item))
        contents_owners = {} if owner_lines is not None else None
        contents = inventory_technique_contents(item, owner_lines=contents_owners)
        if filling:
            sealed_usage = sealed_technique_usage_text(item)
            lines.extend(
                (
                    "",
                    copy_text("dossier_view._inventory.append.text_01", indent=indent, value=item_display_name(item))
                    + (f" — {sealed_usage}" if sealed_usage else "")
                    + ":",
                )
            )
        if contents_owners:
            owner_lines.update((len(lines) + index, target) for index, target in contents_owners.items())
        lines.extend(f"{indent}{line}" if line else "" for line in contents)
        if children[index]:
            mounted = all(items[child].get("placement_kind") == "mounted" for child in children[index])
            child_usage = inventory_usage_text(
                item, kinds={"mounts"} if mounted else {"physical", "sealing", "occupants"}
            )
            lines.extend(
                (
                    "",
                    f"{indent}{'Установлено в' if mounted else 'В'} «{item_display_name(item)}»"
                    + (f" — {child_usage}" if child_usage else "")
                    + ":",
                )
            )
            for child in children[index]:
                append(child, depth + 1)
            if lines[-1] != "":
                lines.append("")
        elif contents:
            lines.append("")

    for location, title in (
        ("carried", copy_text("dossier_view._inventory.text_01")),
        ("equipped", copy_text("dossier_view._inventory.text_02")),
        ("storage", copy_text("dossier_view._inventory.text_03")),
        (None, copy_text("dossier_view._inventory.text_04")),
    ):
        if roots[location] or location == "carried":
            if not lines or lines[-1] != "":
                lines.append("")
            lines.append(inventory_carried_heading(summary) if location == "carried" else f"{title}:")
            if location == "carried" and (burden := inventory_burden_text(summary)):
                lines.append(burden)
            for index in roots[location]:
                append(index)
    # Historical cycles and unknown locations must never hide an inventory row.
    for index in range(len(items)):
        if index not in visited:
            append(index)
    return lines


def _equipment(sections: Mapping) -> list[str]:
    """Render wallet balance and the grouped inventory tree."""
    wallet = sections.get("wallet")
    balance = _first(wallet, "balance_ryo", "wallet_ryo") if isinstance(wallet, Mapping) else wallet
    return [
        copy_text("dossier_view._equipment.text_01", value=_text(balance)),
        *_inventory(_rows(sections.get("inventory"))),
    ]


def _statistics(sections: Mapping) -> list[str]:
    """Render reputation, team, battle and mission records."""
    data = sections.get("statistics") or {}
    reputation = _rows(sections.get("reputation"))
    lines = (
        [copy_text("dossier_view._statistics.text_01")]
        if reputation
        else [copy_text("dossier_view._statistics.text_02")]
    )
    lines.extend(f"• {_name(_first(row, 'village', 'name'))}: {_text(row.get('value'))}" for row in reputation)
    team = _first(data, "team", "team_name")
    teams = _rows(data.get("teams"))
    team_text = (
        ", ".join(_name(row) + (f" ({_text(row['role'])})" if row.get("role") else "") for row in teams)
        if teams
        else _name(team) if team not in (None, "") else copy_text("dossier_view._statistics.text_03")
    )
    lines.extend(("", copy_text("dossier_view._statistics.text_04", team_text=team_text)))
    battle = _first(data, "battle_statistics", "battles")
    battles = [battle] if isinstance(battle, Mapping) else _rows(battle)
    for row in battles:
        values = [
            f"{title} — {_text(row[key])}"
            for key, title in (
                ("wins", copy_text("dossier_view._statistics.text_05")),
                ("losses", copy_text("dossier_view._statistics.text_06")),
                ("draws", copy_text("dossier_view._statistics.text_07")),
            )
            if row.get(key) is not None
        ]
        if values:
            lines.extend(("", copy_text("dossier_view._statistics.text_08") + "; ".join(values)))
    missions = _rows(_first(data, "mission_statistics", "missions"))
    if missions:
        lines.extend(("", copy_text("dossier_view._statistics.text_09")))
        lines.extend(
            copy_text(
                "dossier_view._statistics.text_10",
                value=_text(_first(row, "rank", "mission_rank")),
                value_2=_text(_first(row, "successes", "success_count")),
                value_3=_text(_first(row, "failures", "failure_count")),
            )
            for row in missions
        )
    return lines


def render_dossier_category(
    category: str, sections: Mapping, *, appearance: Mapping | None = None, presentation=False
) -> str:
    """Render one familiar dossier category without technical validation fields."""
    renderers = {
        "equipment": _equipment,
        "stats": _stats,
        "statistics": _statistics,
        "features": _features,
    }
    if category not in DOSSIER_CATEGORIES:
        raise ValueError("Unknown dossier category")
    title = DOSSIER_CATEGORIES[category]
    icon = ""
    if appearance:
        icon = {"scroll": "📜", "shadow": "🌑", "flame": "🔥"}.get(appearance.get("theme"), "")
        if appearance.get("title"):
            title = f"{appearance['title']} · {title}"
    if category == "overview":
        lines = _overview(sections, presentation=presentation)
    elif category in ("combat", "social"):
        lines = _techniques(sections, category)
    else:
        lines = renderers[category](sections)
    if category in ("combat", "social") and lines:
        return card_blocks(title, lines, icon=icon)
    body = join_text(lines)
    if category == "stats" and body:
        # Only stat names carry emphasis; equipment annotations and group labels stay plain.
        body = StyledText(body, literal_spans=[(0, len(body))])
    if category == "overview" and appearance and appearance.get("tagline"):
        body = join_text([f"«{appearance['tagline']}»", body], separator="\n\n")
    return card(
        title,
        body if body.strip() else copy_text("dossier_view.render_dossier_category.text_01"),
        icon=icon,
    )
