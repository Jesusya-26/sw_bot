"""Readable Russian dossier cards and Telegram keyboard construction."""

from collections.abc import Mapping, Sequence
from datetime import timedelta, timezone
from decimal import Decimal
from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.display_values import VALUE_LABELS as EXTRA_VALUE_LABELS
from sw_bot.interfaces.telegram.display_values import value_label
from sw_bot.interfaces.telegram.import_issues import render_import_issues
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
)
from sw_bot.interfaces.telegram.social_technique_display import render_social_technique

# Preserve the public import path used by existing adapters and clients.
from sw_bot.interfaces.telegram.style import split_text  # pylint: disable=unused-import
from sw_bot.interfaces.telegram.style import card, card_blocks, join_text
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_controls import control_stat_label, technique_control_label
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS, TYPE_LABELS
from sw_bot.modules.characters.profile_links import first_origin_post
from sw_bot.modules.dossiers.editing import LABELS, STAT_LABELS
from sw_bot.modules.inventory.loads import annotate_inventory_usage
from sw_bot.modules.workflow.contracts import RequestDTO, post_links
from sw_bot.modules.world_map.config import world_map_enabled
from sw_bot.shared.text import uppercase_initial

SECTION_TITLES = {
    "profile": copy_text("presentation.text_01"),
    "stats": copy_text("presentation.text_02"),
    "development": copy_text("presentation.text_03"),
    "features": copy_text("dossier_view.text_07"),
    "reputation": copy_text("presentation.text_05"),
    "techniques": copy_text("presentation.text_06"),
    "inventory": copy_text("presentation.text_07"),
    "wallet": copy_text("presentation.text_08"),
    "statistics": copy_text("dossier_view.text_06"),
}
SECTION_ICONS = {
    "profile": copy_text("icons.character"),
    "stats": copy_text("icons.stats"),
    "development": copy_text("icons.development"),
    "features": copy_text("icons.features"),
    "reputation": copy_text("icons.reputation"),
    "techniques": copy_text("icons.techniques"),
    "inventory": copy_text("icons.inventory"),
    "wallet": copy_text("icons.wallet"),
    "statistics": copy_text("icons.statistics"),
}
REQUEST_STATUS_ICONS = {
    "pending": copy_text("icons.pending"),
    "approved": copy_text("icons.success"),
    "rejected": copy_text("icons.rejected"),
    "cancelled": copy_text("icons.cancelled"),
}
VALUE_LABELS = {
    "pending": copy_text("presentation.text_10"),
    "approved": copy_text("presentation.text_11"),
    "rejected": copy_text("presentation.text_12"),
    "cancelled": copy_text("presentation.text_13"),
    "active": copy_text("presentation.text_14"),
    "dead": copy_text("presentation.text_15"),
    "archived": copy_text("presentation.text_16"),
    "known": copy_text("presentation.text_17"),
    "learning": copy_text("dossier_view._techniques.text_02"),
    "sealed": copy_text("presentation.text_19"),
    "carried": copy_text("dossier_view._inventory.text_01"),
    "equipped": copy_text("dossier_view._inventory.text_02"),
    "storage": copy_text("dossier_view._inventory.text_03"),
    "new": copy_text("presentation.text_23"),
    "good": copy_text("presentation.text_24"),
    "worn": copy_text("presentation.text_25"),
    "damaged": copy_text("presentation.text_26"),
    "broken": copy_text("presentation.text_27"),
    "combat": copy_text("presentation.text_28"),
    "social": copy_text("presentation.text_29"),
    "attack": copy_text("presentation.text_30"),
    "defense": copy_text("presentation.text_31"),
    "support": copy_text("presentation.text_32"),
    "special": copy_text("presentation.text_33"),
    "tactical": copy_text("presentation.text_34"),
    "flexible": copy_text("presentation.text_35"),
    "unique_talent": copy_text("presentation.text_36"),
    "injury": copy_text("presentation.text_37"),
    "seal": copy_text("presentation.text_38"),
    "curse": copy_text("presentation.text_39"),
    "blessing": copy_text("presentation.text_40"),
    "title": copy_text("presentation.text_41"),
    "other": copy_text("presentation.text_42"),
    "technique": copy_text("presentation.text_43"),
    "poison": copy_text("presentation.text_44"),
    "enchantment": copy_text("presentation.text_45"),
    "craft": copy_text("presentation.text_46"),
    "damage": copy_text("presentation.text_47"),
    "custom": copy_text("presentation.text_33"),
    "konoha": copy_text("presentation.text_49"),
    "suna": copy_text("presentation.text_50"),
    "shiga": copy_text("presentation.text_51"),
    "kiri": copy_text("presentation.text_52"),
    "iwa": copy_text("presentation.text_53"),
    "kumo": copy_text("presentation.text_54"),
    "none": copy_text("presentation.text_55"),
    "academy_student": copy_text("presentation.text_56"),
    "genin": copy_text("presentation.text_57"),
    "chunin": copy_text("presentation.text_58"),
    "jonin": copy_text("presentation.text_59"),
    "kage": copy_text("presentation.text_60"),
    "solo": copy_text("presentation.text_61"),
    "co_role": copy_text("presentation.text_62"),
    "stored": copy_text("display_values.text_76"),
    "mounted": copy_text("display_values.text_77"),
    "sheet": copy_text("presentation.text_65"),
    "medium": copy_text("presentation.text_66"),
    "large": copy_text("presentation.text_67"),
    "self": copy_text("presentation.text_68"),
    "bounded": copy_text("presentation.text_69"),
    "unbounded": copy_text("presentation.text_70"),
    "medical": copy_text("presentation.text_71"),
    "sensory": copy_text("presentation.text_72"),
}
VALUE_LABELS.update(TYPE_LABELS)
VALUE_LABELS.update(SUBTYPE_LABELS)
VALUE_LABELS.update(EXTRA_VALUE_LABELS)
REQUEST_TITLES = {
    "character_profile": copy_text("presentation.text_73"),
    "character_registration": copy_text("presentation.text_74"),
    "post": copy_text("presentation.text_75"),
    "manual_adjustment": copy_text("presentation.text_76"),
}
PROFILE_LABELS = {
    "name": copy_text("dossier_view._overview.text_01"),
    "age": copy_text("dossier_view._overview.text_04"),
    "height_cm": copy_text("dossier_view._overview.text_05"),
    "weight_kg": copy_text("dossier_view._overview.text_06"),
    "village": copy_text("dossier_view._overview.text_02"),
    "rank": copy_text("dossier_view._overview.text_03"),
    "clan": copy_text("display_values.text_38"),
    "status": copy_text("presentation.text_84"),
    "questionnaire_url": copy_text("dossier_view._overview.text_08"),
    "origin_post_urls": copy_text("presentation.text_86"),
    "notes": copy_text("dossier_view._overview.text_09"),
}


def main_keyboard(actor: Actor, *, player_cabinet: bool = False) -> ReplyKeyboardMarkup:
    """Build the primary menu for the caller's current character and administration access."""
    rows = [
        [copy_text("presentation.main_keyboard.text_01"), copy_text("presentation.main_keyboard.text_02")],
    ]
    administration = actor.is_superadmin or actor.admin_village_ids or actor.is_questionnaire_reviewer
    map_row = [copy_text("world_map.menu")] if world_map_enabled() else []
    if player_cabinet and administration:
        rows.append([*map_row, copy_text("navigation.main.more")])
    else:
        if map_row:
            rows.append(map_row)
        secondary = (
            copy_text("navigation.main.more") if player_cabinet else copy_text("presentation.main_keyboard.text_04")
        )
        rows.append([copy_text("presentation.main_keyboard.text_03"), secondary])
    if player_cabinet:
        rows.insert(0, [copy_text("shinobipass.player.menu")])
    else:
        rows.append([copy_text("shinobipass.menu")])
    if administration:
        rows.append([copy_text("presentation.main_keyboard.text_05")])
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=text) for text in row] for row in rows], resize_keyboard=True
    )


def inline(rows: list[list[tuple[str, str] | InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    """Build a Telegram inline keyboard from labels and callback or link destinations."""
    buttons = []
    for row in rows:
        converted = []
        for button in row:
            if isinstance(button, InlineKeyboardButton):
                converted.append(button)
                continue
            label, callback_data = button
            if not isinstance(label, str) or not label.strip():
                raise ValueError("Button text must be nonempty")
            if not isinstance(callback_data, str) or not 1 <= len(callback_data.encode("utf-8")) <= 64:
                raise ValueError("Callback data must contain between 1 and 64 UTF-8 bytes")
            converted.append(InlineKeyboardButton(text=label, callback_data=callback_data))
        if converted:
            buttons.append(converted)
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def _value(value: Any) -> str:
    """Format a dossier value with the appropriate human-readable label."""
    if value is None or value == "":
        return copy_text("dossier_view._text.text_01")
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    if isinstance(value, Decimal):
        result = format(value, "f")
        return result.rstrip("0").rstrip(".") if "." in result else result
    return VALUE_LABELS.get(value, str(value)) if isinstance(value, str) else str(value)


def _first(row: Mapping, *names: str) -> Any:
    """Return the first nonempty value found under the supplied field names."""
    for name in names:
        if name in row:
            return row[name]
    return None


def _field_value(field: str, value: Any) -> str:
    """Format one dossier field according to its name and value."""
    return _value(value_label(value, field))


def _rows(value: Any) -> list:
    """Normalize the supplied section into a list of display rows."""
    return list(value) if isinstance(value, (list, tuple)) else []


def _named(value: Any) -> str:
    """Resolve the display name of a plain or structured dossier value."""
    return _value(_first(value, "custom_name", "name", "code")) if isinstance(value, Mapping) else _value(value)


def _profile(data: Mapping) -> list[str]:
    """Render the player-facing profile and its approved registration links."""
    lines = []
    for name, label in PROFILE_LABELS.items():
        value = data.get(name)
        if name == "origin_post_urls":
            value = first_origin_post(value)
        lines.append(f"{label}: {_value(value)}")
    return lines


def _stats(data: Sequence) -> list[str]:
    """Render the available character stats and their separate components."""
    lines = []
    for row in data:
        if lines:
            lines.append("")
        name = (
            control_stat_label(row)
            or row.get("name")
            or STAT_LABELS.get(row.get("code"), row.get("code") or copy_text("dossier_view._stat_line.text_01"))
        )
        lines.append(f"• {name}")
        lines.append(
            " · ".join(
                f"{label}: {_value(_first(row, *names))}"
                for label, names in (
                    (copy_text("display_values.text_23"), ("base_value", "base")),
                    (copy_text("display_values.text_24"), ("bonus_value", "bonus")),
                    (copy_text("display_values.text_25"), ("temporary_value", "temporary")),
                )
            )
        )
        if "total_value" in row:
            lines.append(copy_text("presentation._stats.text_05", value=_value(row["total_value"])))
    return lines


def _development(data: Mapping) -> list[str]:
    """Render the character's classes, elements and improved genome."""
    lines = []
    for name, label in (
        ("classes", copy_text("presentation._development.text_01")),
        ("elements", copy_text("presentation._development.text_02")),
        ("genomes", copy_text("display_values.text_19")),
    ):
        entries = _rows(data.get(name))
        lines.append(
            f"{label}: "
            + (
                ", ".join(
                    _named(entry)
                    + (
                        f" · {entry.get('stage_name') or entry.get('stage_code') or entry.get('stage')}"
                        if name == "genomes"
                        and (entry.get("stage_name") or entry.get("stage_code") or entry.get("stage"))
                        else ""
                    )
                    + (
                        copy_text("dossier_view._names.text_01")
                        if isinstance(entry, Mapping) and entry.get("is_active") is False
                        else ""
                    )
                    for entry in entries
                )
                if entries
                else copy_text("dossier_view._text.text_01")
            )
        )
    return lines


def _features(data: Sequence) -> list[str]:
    """Render the character's talents, injuries and other features."""
    lines = []
    for row in data:
        if lines:
            lines.append("")
        suffix = copy_text("dossier_view._features.text_01") if row.get("is_active") is False else ""
        lines.append(f"• {_value(row.get('name'))}{suffix}")
        lines.append(copy_text("presentation._features.text_02", value=_value(row.get("feature_type"))))
        if row.get("description"):
            lines.append(uppercase_initial(str(row["description"])))
    return lines


def _reputation(data: Sequence) -> list[str]:
    """Render reputation by village from the supplied section rows."""
    return [f"{_value(_first(row, 'name', 'village'))}: {_value(row.get('value'))}" for row in data]


def _technique_fields(row: Mapping) -> Mapping:
    """Combine matched catalog mechanics with the recorded name and description."""
    catalog = row.get("catalog_entry")
    if not isinstance(catalog, Mapping):
        return row
    values = {
        **row,
        **{key: value for key, value in catalog.items() if value is not None and key not in {"name", "description"}},
    }
    values["description"] = row.get("description") or catalog.get("description")
    return values


def _techniques(data: Any) -> list[str]:
    """Render a dossier technique section using its supplied catalog values."""
    if isinstance(data, Mapping):
        entries = [(kind, row) for kind in ("combat", "social") for row in _rows(data.get(kind))]
    else:
        entries = [(row.get("kind"), row) for row in _rows(data)]
    blocks = []
    for kind, row in sorted(entries, key=lambda entry: rank_order(entry[1])):
        row = _technique_fields(row)
        lines = []
        rank = f" [{row['rank']}]" if row.get("rank") else ""
        lines.append(f"• {_value(row.get('name'))}{rank} · {_value(kind)}")
        if kind == "social":
            lines = [render_social_technique(row, title=lines[0])]
        lines.append(
            copy_text("presentation._techniques.text_01", value=_value(_first(row, "status", "learning_status")))
        )
        progress = _first(row, "training_posts", "training_posts_count")
        if progress is not None or _first(row, "status", "learning_status") == "learning":
            lines.append(copy_text("presentation._techniques.text_02", value=_value(progress)))
        if kind == "combat" and (row.get("technique_type") or row.get("technique_subtype")):
            classification = TYPE_LABELS.get(row.get("technique_type"), row.get("technique_type")) or copy_text(
                "dossier_view._text.text_01"
            )
            subtype = SUBTYPE_LABELS.get(row.get("technique_subtype"), row.get("technique_subtype"))
            lines.append(
                copy_text("presentation._techniques.text_04", classification=classification)
                + (f" ({subtype})" if subtype else "")
            )
        if kind == "combat" and row.get("technique_type") == "attack":
            lines.append(
                copy_text(
                    "presentation._techniques.text_05",
                    value=ATTACK_SPEED_LABELS.get(row.get("attack_speed"), "не указана"),
                )
            )
        for name in (
            "category",
            "activation_chakra_cost",
            "maintenance_chakra_cost",
        ):
            if row.get(name) is not None:
                lines.append(f"  {LABELS[name]}: {_field_value(name, row[name])}")
        if control := technique_control_label(row):
            lines.append(copy_text("presentation._techniques.text_06", chakra_control_name=control))
        if kind != "social" and row.get("description"):
            lines.append(uppercase_initial(str(row["description"])))
        blocks.append(join_text(lines))
    return blocks


def _modification_properties(properties: Mapping) -> list[str]:
    """Present additional modification properties using the dossier field labels."""
    lines = []
    for field, value in properties.items():
        label = {
            "mount_scope": copy_text("presentation._modification_properties.text_01"),
            "attack_speed": copy_text("presentation._modification_properties.text_02"),
            "source_notes": copy_text("presentation._modification_properties.text_03"),
            "poison_name": copy_text("presentation._modification_properties.text_04"),
            "poison_type": copy_text("presentation._modification_properties.text_04"),
            "weapon_class": copy_text("presentation._modification_properties.text_06"),
            "armor_class": copy_text("presentation._modification_properties.text_07"),
            "armor_points": copy_text("presentation._modification_properties.text_07"),
            "slot_cost": copy_text("presentation._modification_properties.text_09"),
            "effect_duration": copy_text("presentation._modification_properties.text_10"),
            "potency": copy_text("presentation._modification_properties.text_11"),
            "permanent": copy_text("presentation._modification_properties.text_12"),
            "power_multiplier": copy_text("presentation._modification_properties.text_13"),
        }.get(field, LABELS.get(field, field))
        if isinstance(value, Mapping):
            lines.append(f"{label}:")
            lines.extend(f"  {line}" for line in _modification_properties(value))
        elif isinstance(value, (list, tuple)):
            lines.append(f"{label}:")
            lines.extend(f"  {_field_value(field, entry)}" for entry in value)
        else:
            lines.append(f"{label}: {_field_value(field, value)}")
    return lines


def _inventory_extensions(item: Mapping) -> list[str]:
    """Describe instance capabilities independently from the shared item template."""
    lines = []
    if item.get("placement_kind") and _first(item, "parent_item_id", "parent_key") is not None:
        placement = item["placement_kind"]
        lines.append(
            copy_text("inventory_effects.InventoryEffectPresenter._fields.text_01")
            + _field_value("placement_kind", placement)
        )
    if item.get("compartment_index") is not None:
        lines.append(copy_text("presentation._inventory_extensions.text_02", value=_value(item["compartment_index"])))
    host = item.get("mount_host")
    if isinstance(host, Mapping):
        used = host.get("slots_used")
        capacity = _value(host.get("slot_capacity"))
        lines.append(
            copy_text("presentation._inventory_extensions.text_03", value=_value(used), capacity=capacity)
            if used is not None
            else copy_text("presentation._inventory_extensions.text_04", capacity=capacity)
        )
        if host.get("part_kind"):
            part = {
                "body": copy_text("display_values.text_26"),
                "head": copy_text("display_values.text_27"),
                "limb": copy_text("display_values.text_28"),
            }.get(host["part_kind"], host["part_kind"])
            lines.append(copy_text("presentation._inventory_extensions.text_08", part=part))
        if host.get("material_code"):
            lines.append(
                copy_text(
                    "presentation._inventory_extensions.text_09",
                    value=_field_value("material_code", host["material_code"]),
                )
            )
    installation = item.get("installation")
    if isinstance(installation, Mapping):
        lines.append(
            copy_text("presentation._inventory_extensions.text_10", value=_value(installation.get("slot_cost")))
        )
    if isinstance(item.get("sealing_profile"), Mapping):
        lines.extend(_personal_sealing(item["sealing_profile"]))
    return lines


def _personal_sealing(profile: Mapping) -> list[str]:
    """Show the provenance and explicitly reviewed permissions of a personal seal."""
    lines = [copy_text("presentation._personal_sealing.text_01")]
    for field, label in (
        ("source_feature_name", copy_text("presentation._personal_sealing.text_02")),
        ("allowed_character_name", copy_text("presentation._personal_sealing.text_03")),
        ("equivalent_paper_grade", copy_text("presentation._personal_sealing.text_04")),
        ("max_technique_rank", copy_text("presentation._personal_sealing.text_05")),
        ("technique_specialization", copy_text("presentation._personal_sealing.text_06")),
    ):
        if profile.get(field) is not None:
            lines.append(f"  {label}: {_value(profile[field])}")
    size = profile.get("carrier_size_class")
    if size is not None:
        sizes = {
            "small": copy_text("display_values.text_35"),
            "medium": copy_text("display_values.text_36"),
            "large": copy_text("display_values.text_73"),
            "huge": copy_text("display_values.text_37"),
        }
        lines.append(copy_text("presentation._personal_sealing.text_11", value=sizes.get(size, size)))
    if not profile.get("allowed_character_name") and profile.get("allowed_character"):
        lines.append(copy_text("presentation._personal_sealing.text_12", value=_value(profile["allowed_character"])))
    equipment_targets = any(
        profile.get(field) for field in ("allows_items", "allows_artifacts", "allows_characters", "allows_remains")
    )
    if equipment_targets or (not profile.get("allows_techniques") and profile.get("capacity") is not None):
        capacity = (
            copy_text("presentation._personal_sealing.text_13")
            if profile.get("capacity_mode") == "unbounded"
            else _value(profile.get("capacity"))
        )
        lines.append(copy_text("presentation._personal_sealing.text_14", capacity=capacity))
    if profile.get("compartment_count") is not None and (equipment_targets or profile["compartment_count"] > 1):
        lines.append(copy_text("presentation._personal_sealing.text_15", value=_value(profile["compartment_count"])))
    if profile.get("max_occupants") is not None and (profile.get("allows_characters") or profile.get("allows_remains")):
        lines.append(copy_text("presentation._personal_sealing.text_16", value=_value(profile["max_occupants"])))
    allowed = [
        label
        for field, label in (
            ("allows_items", copy_text("presentation._personal_sealing.text_17")),
            ("allows_artifacts", copy_text("presentation._personal_sealing.text_18")),
            ("allows_characters", copy_text("presentation._personal_sealing.text_19")),
            ("allows_remains", copy_text("presentation._personal_sealing.text_20")),
            ("allows_techniques", copy_text("import_issues.text_06")),
        )
        if profile.get(field)
    ]
    if allowed:
        lines.append(copy_text("presentation._personal_sealing.text_22") + ", ".join(allowed))
    if profile.get("supports_stasis") is not None and (profile.get("allows_characters") or profile["supports_stasis"]):
        lines.append(copy_text("presentation._personal_sealing.text_23", value=_value(profile["supports_stasis"])))
    return lines


def _inventory_measures(item: Mapping) -> list[str]:
    """Present recorded unit weight and capacity without inventing missing values."""
    lines = []
    weight = item.get("weight")
    if weight is not None:
        lines.append(copy_text("presentation._inventory_measures.text_01", value=_value(weight)))
    if item.get("capacity") is not None:
        unit = (
            copy_text("presentation._inventory_measures.text_02") if item.get("capacity_unit") == "projectile" else ""
        )
        label = (
            copy_text("presentation._inventory_measures.text_03")
            if item.get("storage_kind") != "sealing"
            else copy_text("presentation._inventory_measures.text_04")
        )
        lines.append(f"{label}: {_value(item['capacity'])}{unit}")
    return lines


def _visible_modification_properties(modification: Mapping, embedded: bool) -> dict:
    """Keep source signatures out of the accepted equipment presentation."""
    properties = dict(modification["properties"])
    if embedded:
        properties.pop("permanent", None)
        properties.pop("power_multiplier", None)
    properties.pop("source_notes", None)
    properties.pop("technique_owner_label", None)
    return properties


def _inventory_modification_lines(item, indent):
    """List visible modifications and their authors without repeating embedded techniques."""
    lines = []
    for modification in _rows(item.get("modifications")):
        embedded = is_technique_modification(item, modification)
        if not embedded:
            lines.append(
                f"{indent}  ↳ {_value(modification.get('modification_type'))}: {_value(modification.get('name'))}"
            )
        if modification.get("description") and not embedded:
            lines.append(f"{indent}    {modification['description']}")
        author = modification_author(modification)
        if author and not embedded:
            lines.append(copy_text("presentation._inventory.append.text_10", indent=indent, author=author))
        if isinstance(modification.get("properties"), Mapping):
            properties = _visible_modification_properties(modification, embedded)
            lines.extend(f"{indent}    {line}" for line in _modification_properties(properties))
    return lines


def _inventory(data: Sequence) -> list[str]:
    """Render the inventory tree, including nested storage and item effects."""
    items = group_inventory(data)
    summary = annotate_inventory_usage(items)

    def key_of(item):
        """Choose the item key used to attach child rows to their inventory parent."""
        return _first(item, "inventory_item_id", "key") or ("display", id(item))

    by_key = {key_of(item): item for item in items}
    children = {}
    for item in items:
        parent = _first(item, "parent_item_id", "parent_key")
        children.setdefault(parent if parent in by_key else None, []).append(item)
    lines, visited = [], set()

    def append(item: Mapping, depth: int) -> None:
        # The tree walker keeps every optional historical inventory field visible.
        # pylint: disable=too-many-branches
        """Add a display row and its nested storage groups to the inventory output."""
        key = key_of(item)
        if key in visited:
            return
        visited.add(key)
        if lines and not depth:
            lines.append("")
        indent = "  " * min(depth, 20)
        name = item_display_name(item)
        usage = inventory_usage_text(item)
        lines.append(f"{indent}• {_value(name)} ×{_value(item.get('quantity'))}" + (f" — {usage}" if usage else ""))
        catalog_name = item.get("catalog_name")
        if catalog_name and catalog_name != name:
            lines.append(copy_text("presentation._inventory.append.text_01", indent=indent, catalog_name=catalog_name))
        if item.get("location"):
            lines.append(
                copy_text("presentation._inventory.append.text_02", indent=indent, value=_value(item["location"]))
            )
        for field, label in (
            ("equipment_slot", copy_text("inventory_effects.text_02")),
            ("condition", copy_text("inventory_effects.text_03")),
            ("durability", copy_text("inventory_effects.text_04")),
            ("price_ryo", copy_text("presentation._inventory.append.text_06")),
            ("pack_size", copy_text("presentation._inventory.append.text_07")),
            ("weapon_class", copy_text("display_names.text_02")),
            ("armor_points", copy_text("display_names.text_03")),
        ):
            if item.get(field) is not None:
                lines.append(f"{indent}  {label}: {_field_value(field, item[field])}")
        lines.extend(f"{indent}  {line}" for line in _inventory_measures(item))
        lines.extend(f"{indent}  {line}" for line in _inventory_extensions(item))
        description = item.get("description")
        if description:
            lines.extend(f"{indent}  {line}" for line in inventory_item_notes(item, description))
        lines.extend(_inventory_modification_lines(item, indent))
        lines.extend(
            f"{indent}{line}" if line else "" for line in inventory_technique_contents(item, descriptions=True)
        )
        if depth < 100:
            for child in children.get(key, []):
                append(child, depth + 1)

    for location, title in (
        ("carried", copy_text("dossier_view._inventory.text_01")),
        ("equipped", copy_text("dossier_view._inventory.text_02")),
        ("storage", copy_text("dossier_view._inventory.text_03")),
        (None, copy_text("dossier_view._inventory.text_04")),
    ):
        roots = [item for item in children.get(None, []) if item.get("location") == location]
        if roots or location == "carried":
            if lines:
                lines.append("")
            lines.append(inventory_carried_heading(summary) if location == "carried" else f"{title}:")
            if location == "carried" and (burden := inventory_burden_text(summary)):
                lines.append(burden)
            for item in roots:
                append(item, 0)
    # Malformed historical data must not make a card disappear or recurse forever.
    for item in items:
        if key_of(item) not in visited:
            append(item, 0)
    return lines


def _wallet(data: Any) -> list[str]:
    """Format the player's current wallet balance."""
    balance = _first(data, "balance_ryo", "wallet_ryo") if isinstance(data, Mapping) else data
    return [copy_text("presentation._wallet.text_01", value=_value(balance))]


def _statistics(data: Mapping) -> list[str]:
    """Render mission and battle totals from the character statistics data."""
    lines = []
    battle = data.get("battle_statistics", data.get("battles"))
    battles = _rows(battle) if not isinstance(battle, Mapping) else [battle]
    for row in battles:
        lines.append(
            copy_text(
                "presentation._statistics.text_01",
                value=_value(row.get("wins")),
                value_2=_value(row.get("losses")),
                value_3=_value(row.get("draws")),
            )
        )
    for row in _rows(data.get("mission_statistics", data.get("missions"))):
        lines.append(
            copy_text(
                "presentation._statistics.text_02",
                value=_value(_first(row, "mission_rank", "rank")),
                value_2=_value(_first(row, "success_count", "successes")),
                value_3=_value(_first(row, "failure_count", "failures")),
            )
        )
    return lines


def render_section(section: str, data: Any) -> str:
    """Render a single named dossier section using the shared presentation format."""
    renderers = {
        "profile": _profile,
        "stats": _stats,
        "development": _development,
        "features": _features,
        "reputation": _reputation,
        "techniques": _techniques,
        "inventory": _inventory,
        "wallet": _wallet,
        "statistics": _statistics,
    }
    if section not in renderers:
        raise ValueError("Unknown dossier section")
    lines = renderers[section](data) if data is not None else []
    if section == "techniques" and lines:
        return card_blocks(SECTION_TITLES[section], lines, icon=SECTION_ICONS[section])
    return card(
        SECTION_TITLES[section],
        "\n".join(lines) if lines else copy_text("dossier_view.render_dossier_category.text_01"),
        icon=SECTION_ICONS[section],
    )


def render_import(snapshot: dict, issues: Sequence) -> str:
    """Render the parsed dossier preview and its unresolved import issues."""
    lines = render_import_overview(snapshot).splitlines()
    unknown = _rows(snapshot.get("unrecognized_blocks"))
    if unknown:
        lines.extend(["", copy_text("presentation.render_import.text_01", value=len(unknown))])
        lines.extend(str(block)[:400] for block in unknown[:3])
        if len(unknown) > 3:
            lines.append(copy_text("presentation.render_import.text_02", value=len(unknown) - 3))
    if issues:
        lines.extend(["", copy_text("presentation.render_import.text_03")])
        lines.extend(render_import_issues(snapshot, issues))
    return card(copy_text("presentation.render_import.text_04"), "\n".join(lines), icon=copy_text("icons.card"))


def render_request(request: RequestDTO) -> str:
    """Render a compact request summary for player and review screens."""
    status = f"{REQUEST_STATUS_ICONS.get(request.status, '')} {_value(request.status)}".strip()
    lines = [
        REQUEST_TITLES.get(request.request_type, copy_text("presentation.render_request.text_01")),
        copy_text("presentation.render_request.text_02", status=status),
        request_attribution(request),
    ]
    if request.description:
        lines.extend(["", copy_text("presentation.render_request.text_03"), str(request.description)])
    payload = request.payload or {}
    links = post_links(payload)
    for name, label in (
        ("post_type", copy_text("presentation.render_request.text_04")),
        ("url", copy_text("presentation.render_request.text_05")),
        ("post_url", copy_text("presentation.render_request.text_05")),
        ("title", copy_text("presentation.render_request.text_07")),
    ):
        if payload.get(name) is not None and (name != "url" or len(links) <= 1):
            lines.append(f"{label}: {_value(payload[name])}")
    if len(links) > 1:
        lines.extend([copy_text("presentation.render_request.post_links"), *links])
    source_ids = payload.get("source_ids", payload.get("sources", []))
    if source_ids:
        lines.append(copy_text("presentation.render_request.text_08", value=len(source_ids)))
    if request.review_note:
        lines.extend(["", copy_text("presentation.render_request.text_09"), str(request.review_note)])
    if request.result_character_id is not None:
        lines.append(copy_text("presentation.render_request.text_10"))
    return card(
        copy_text("presentation.render_request.text_11", request_id=request.request_id),
        "\n".join(lines),
        icon=copy_text("icons.request"),
    )


def request_attribution(request: RequestDTO) -> str:
    """Identify the submitter and display submission time in Moscow's UTC+3 offset."""
    name = request.submitter_display_name or copy_text("presentation.request_attribution.text_01")
    sender = f"@{request.submitter_username.lstrip('@')}" if request.submitter_username else name
    submitted = request.created_at
    if submitted is not None:
        if submitted.tzinfo is None:
            submitted = submitted.replace(tzinfo=timezone.utc)
        date = submitted.astimezone(timezone(timedelta(hours=3))).strftime(
            copy_text("presentation.request_attribution.text_02")
        )
    else:
        date = copy_text("dossier_view._statistics.text_03")
    return copy_text("presentation.request_attribution.text_04", sender=sender, date=date)


def render_import_overview(snapshot: Mapping) -> str:
    """Introduce a dossier using familiar profile values rather than collection counts."""
    profile = snapshot.get("profile", {})
    classes = ", ".join(normalize_name(_value(value)) for value in snapshot.get("classes", ()))
    elements = ", ".join(normalize_name(_value(value)) for value in snapshot.get("elements", ()))
    genomes = ", ".join(
        normalize_name(value["name"]) + (f" · {value['stage']}" if value.get("stage") else "")
        for value in snapshot.get("genomes", ())
    )
    lines = [
        copy_text("presentation.render_import_overview.text_01", value=normalize_name(_value(profile.get("name")))),
        copy_text("presentation.render_import_overview.text_02", value=normalize_name(_value(profile.get("village")))),
        copy_text("presentation.render_import_overview.text_03", value=normalize_name(_value(profile.get("rank")))),
        copy_text("presentation.render_import_overview.text_04", value=_value(profile.get("age"))),
        copy_text("presentation.render_import_overview.text_05", value=classes or "не указан"),
        copy_text("presentation.render_import_overview.text_06", value=elements or "не указаны"),
        copy_text("presentation.render_import_overview.text_07", value=genomes or "не указан"),
    ]
    if puppets := snapshot.get("puppets"):
        lines.extend(["", "Марионетки"])
        lines.extend(f"• {puppet['name']} — позиций модулей: {len(puppet['module_keys'])}" for puppet in puppets)
    lines.extend(["", copy_text("presentation.render_import_overview.text_08")])
    return "\n".join(lines)
