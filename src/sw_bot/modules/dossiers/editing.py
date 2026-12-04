"""Human-labelled, whitelisted field corrections for dossier dialogs."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sw_bot.messages import text as copy_text
from sw_bot.modules.characters.profile_links import MAX_NEW_ORIGIN_POSTS

from .contracts import BOOLEAN_FIELDS, DECIMAL_FIELDS, INTEGER_FIELDS, DossierSnapshot

LABELS = {
    "is_artisan_prepared": copy_text("artisan_seal.label"),
    "catalog_name": copy_text("editing.LABELS.text_01"),
    "unit_weight": copy_text("editing.LABELS.text_02"),
    "placement_kind": copy_text("editing.LABELS.text_03"),
    "compartment_index": copy_text("editing.LABELS.text_04"),
    "sealing_profile": copy_text("presentation._personal_sealing.text_01"),
    "mount_host": copy_text("review_editor._group.text_07"),
    "sealed_technique": copy_text("review_editor._group.text_06"),
    "technique": copy_text("presentation.text_43"),
    "sealing_technique": copy_text("form_inventory.text_14"),
    "sealed_by": copy_text("editing.LABELS.text_10"),
    "source_feature_key": copy_text("editing.LABELS.text_11"),
    "allowed_character": copy_text("editing.LABELS.text_12"),
    "carrier_size_class": copy_text("editing.LABELS.text_13"),
    "equivalent_paper_grade": copy_text("editing.LABELS.text_14"),
    "capacity_mode": copy_text("admin_contract.LABELS.text_40"),
    "compartment_count": copy_text("admin_contract.LABELS.text_42"),
    "allows_items": copy_text("admin_contract.LABELS.text_44"),
    "allows_artifacts": copy_text("admin_contract.LABELS.text_45"),
    "allows_characters": copy_text("admin_contract.LABELS.text_46"),
    "allows_remains": copy_text("admin_contract.LABELS.text_47"),
    "allows_techniques": copy_text("admin_contract.LABELS.text_48"),
    "supports_stasis": copy_text("admin_contract.LABELS.text_49"),
    "max_technique_rank": copy_text("admin_contract.LABELS.text_51"),
    "technique_specialization": copy_text("editing.LABELS.text_24"),
    "max_occupants": copy_text("admin_contract.LABELS.text_54"),
    "slot_capacity": copy_text("editing.LABELS.text_26"),
    "part_kind": copy_text("presentation._modification_properties.text_01"),
    "material_code": copy_text("admin_contract.LABELS.text_60"),
    "name": copy_text("presentation.render_request.text_07"),
    "age": copy_text("dossier_view._overview.text_04"),
    "height_cm": copy_text("dossier_view._overview.text_05"),
    "weight_kg": copy_text("dossier_view._overview.text_06"),
    "village": copy_text("dossier_view._overview.text_02"),
    "rank": copy_text("dossier_view._overview.text_03"),
    "clan": copy_text("display_values.text_38"),
    "biography": copy_text("editing.LABELS.text_36"),
    "questionnaire_url": copy_text("dossier_view._overview.text_08"),
    "origin_post_urls": copy_text("presentation.text_86"),
    "notes": copy_text("dossier_view._overview.text_09"),
    "base": copy_text("editing.LABELS.text_40"),
    "bonus": copy_text("display_values.text_24"),
    "temporary": copy_text("editing.LABELS.text_42"),
    "code": copy_text("editing.LABELS.text_43"),
    "feature_type": copy_text("editing.LABELS.text_44"),
    "description": copy_text("village_management_fields.text_10"),
    "is_active": copy_text("village_management_fields.text_39"),
    "value": copy_text("editing.LABELS.text_47"),
    "kind": copy_text("form_common.text_23"),
    "technique_type": copy_text("editing.LABELS.text_49"),
    "technique_subtype": copy_text("editing.LABELS.text_50"),
    "category": copy_text("admin_contract.LABELS.text_25"),
    "activation_chakra_cost": copy_text("editing.LABELS.text_52"),
    "maintenance_chakra_cost": copy_text("editing.LABELS.text_53"),
    "maintenance_enabled": copy_text("admin_contract.LABELS.text_14"),
    "attack_speed": copy_text("editing.LABELS.text_55"),
    "chakra_control_stat_id": copy_text("admin_contract.LABELS.text_23"),
    "chakra_control_name": copy_text("admin_contract.LABELS.text_23"),
    "status": copy_text("form_common.text_10"),
    "training_posts": copy_text("editing.LABELS.text_60"),
    "stage": copy_text("editing.LABELS.text_61"),
    "parent_key": copy_text("display_values.text_07"),
    "quantity": copy_text("inventory_effects.text_01"),
    "weight": copy_text("admin_contract.LABELS.text_27"),
    "price_ryo": copy_text("presentation._inventory.append.text_06"),
    "pack_size": copy_text("presentation._inventory.append.text_07"),
    "is_stackable": copy_text("editing.LABELS.text_67"),
    "is_wearable": copy_text("equipment.catalog.is_wearable"),
    "equipment_group": copy_text("equipment.catalog.group"),
    "is_container": copy_text("display_values.text_07"),
    "capacity": copy_text("admin_contract.LABELS.text_32"),
    "location": copy_text("editing.LABELS.text_70"),
    "equipment_slot": copy_text("editing.LABELS.text_71"),
    "condition": copy_text("inventory_effects.text_03"),
    "durability": copy_text("inventory_effects.text_04"),
    "modification_type": copy_text("editing.LABELS.text_74"),
    "author": copy_text("inventory_display._technique_attribution.text_02"),
    "wallet_ryo": copy_text("editing.LABELS.text_76"),
    "wins": copy_text("editing.LABELS.text_77"),
    "losses": copy_text("editing.LABELS.text_78"),
    "draws": copy_text("editing.LABELS.text_79"),
    "successes": copy_text("editing.LABELS.text_80"),
    "failures": copy_text("display_values.text_51"),
}
STAT_LABELS = {
    "chakra": copy_text("review_editor._group.text_12"),
    "charisma": copy_text("editing.STAT_LABELS.text_02"),
    "agility": copy_text("editing.STAT_LABELS.text_03"),
    "perception": copy_text("editing.STAT_LABELS.text_04"),
    "intelligence": copy_text("editing.STAT_LABELS.text_05"),
    "ninjutsu": copy_text("editing.STAT_LABELS.text_06"),
    "taijutsu": copy_text("editing.STAT_LABELS.text_07"),
    "genjutsu": copy_text("technique_taxonomy.SUBTYPE_LABELS.text_06"),
    "kenjutsu": copy_text("editing.STAT_LABELS.text_09"),
    "endurance": copy_text("editing.STAT_LABELS.text_10"),
    "simple_chakra_control": copy_text("admin_contract.CHOICE_LABELS.text_43"),
    "yin_control": copy_text("display_values.text_16"),
    "yang_control": copy_text("display_values.text_17"),
    "wind_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_04"),
    "lightning_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_05"),
    "earth_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_06"),
    "fire_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_07"),
    "water_control": copy_text("element_controls.BASE_CONTROL_LABELS.text_08"),
}
SECTION_LABELS = {
    "profile": copy_text("presentation.text_01"),
    "stats": copy_text("presentation.text_02"),
    "classes": copy_text("style.text_02"),
    "elements": copy_text("fields.text_03"),
    "genomes": copy_text("display_values.text_19"),
    "features": copy_text("fields.text_04"),
    "reputations": copy_text("presentation.text_05"),
    "techniques": copy_text("presentation.text_43"),
    "inventory": copy_text("fields.text_07"),
    "modifications": copy_text("review_groups.path_subject.text_01"),
    "battle_statistics": copy_text("review_editor.editor_entries.text_04"),
    "mission_statistics": copy_text("style.text_25"),
}
INVENTORY_EXTENSIONS = (
    ("sealing_profile", "Личное запечатывание"),
    ("mount_host", "Места для механизмов"),
    ("sealed_technique", "Запечатанная техника"),
    ("sealing_profile.sealing_technique", "Техника запечатывания снаряжения"),
    ("sealed_technique.sealing_technique", "Техника запечатывания техники"),
)


def inventory_extension_choices(item: dict) -> tuple[tuple[str, int, bool], ...]:
    """Return human-labelled toggles whose optional parent already exists."""
    choices = []
    for index, (path, label) in enumerate(INVENTORY_EXTENSIONS):
        parent = item
        for part in path.split(".")[:-1]:
            parent = parent.get(part)
            if parent is None:
                break
        if parent is not None:
            enabled = parent.get(path.split(".")[-1]) is None
            choices.append((("Добавить: " if enabled else "Убрать: ") + label, index, enabled))
    return tuple(choices)


def set_inventory_extension(snapshot: DossierSnapshot, item_index: int, path: str, enabled: bool) -> DossierSnapshot:
    """Initialize or remove one typed proposal without modifying its catalog definition."""
    if path not in {key for key, _ in INVENTORY_EXTENSIONS} or not 0 <= item_index < len(snapshot.inventory):
        raise ValueError(copy_text("dialog.DossierEditor.extensions.text_14"))
    payload = snapshot.as_v2().to_dict()
    parent = payload["inventory"][item_index]
    parts = path.split(".")
    for part in parts[:-1]:
        if parent.get(part) is None:
            raise ValueError(copy_text("dialog.DossierEditor.extensions.text_15"))
        parent = parent[part]
    parent[parts[-1]] = ({"technique": {}} if path == "sealed_technique" else {}) if enabled else None
    return DossierSnapshot.from_dict(payload)


def require_feature_removable(snapshot: DossierSnapshot, index: int) -> None:
    """Keep the stable provenance of a proposed personal sealing capability intact."""
    key = snapshot.features[index].get("key")
    if key and any(
        (item.get(section) or {}).get("source_feature_key") == key
        for item in snapshot.inventory
        for section in ("sealing_profile", "sealed_technique")
    ):
        raise ValueError(copy_text("dossiers.editing.require_feature_removable.text_01"))


@dataclass(frozen=True)
class EditableField:
    """A whitelisted review path, its human label, and the current typed value."""

    path: str
    label: str
    value: Any


def editable_fields(snapshot: DossierSnapshot) -> tuple[EditableField, ...]:
    """Enumerate allowed corrections without exposing internal keys or derived fields."""
    fields = []

    def visit(value: Any, path: str, label: str) -> None:
        """Walk one typed object or collection while retaining its path and display context."""
        if isinstance(value, dict):
            for name, entry in value.items():
                if (
                    name
                    in (
                        "key",
                        "properties",
                        "maintenance_cost_override",
                        "chakra_control_stat_id",
                        "chakra_control_required",
                    )
                    or path == "profile"
                    and name == "biography"
                ):
                    continue
                if path.startswith("techniques.") and name == "activation_chakra_cost":
                    continue
                if path.startswith("techniques.") and (
                    name == "attack_speed"
                    and value.get("technique_type") != "attack"
                    or name == "maintenance_enabled"
                    and value.get("kind") != "combat"
                ):
                    continue
                if entry is None and name in ("mount_host", "sealing_profile", "sealed_technique", "sealing_technique"):
                    continue
                child_path = f"{path}.{name}" if path else name
                child_label = (
                    "Имя" if child_path == "profile.name" else LABELS.get(name, SECTION_LABELS.get(name, name))
                )
                visit(entry, child_path, f"{label} · {child_label}" if label else child_label)
        elif isinstance(value, list) and path != "profile.origin_post_urls":
            for index, entry in enumerate(value):
                title = str(index + 1)
                if isinstance(entry, dict):
                    title = (
                        entry.get("name")
                        or STAT_LABELS.get(entry.get("code"), entry.get("code"))
                        or entry.get("rank")
                        or title
                    )
                visit(entry, f"{path}.{index}", f"{label} · {title}")
        else:
            fields.append(EditableField(path, "Имя" if path == "profile.name" else label, value))

    payload = snapshot.to_dict()
    for section, value in payload.items():
        if section in ("schema_version", "unrecognized_blocks"):
            continue
        if section == "battle_statistics" and value is None:
            value = {"wins": None, "losses": None, "draws": None}
        visit(value, section, LABELS.get(section, SECTION_LABELS.get(section, section)))
    return tuple(fields)


def set_field(snapshot: DossierSnapshot, path: str, value: str | None) -> DossierSnapshot:
    """Apply one typed correction. Paths come only from editable_fields."""
    # pylint: disable=too-many-locals,too-many-branches
    allowed = {field.path for field in editable_fields(snapshot)}
    if path not in allowed:
        raise ValueError(copy_text("dialog.DossierEditor.extensions.text_14"))
    payload = snapshot.to_dict()
    if path.startswith("battle_statistics.") and payload["battle_statistics"] is None:
        payload["battle_statistics"] = {"wins": None, "losses": None, "draws": None}
    components = path.split(".")
    parent = payload
    for component in components[:-1]:
        parent = parent[int(component)] if isinstance(parent, list) else parent[component]
    field = components[-1]
    field_name = field if not field.isdigit() else components[-2]
    text = value.strip() if isinstance(value, str) else value
    if field_name == "origin_post_urls":
        converted = (
            [] if text in (None, "", "—", "∅") else [line.strip() for line in str(text).splitlines() if line.strip()]
        )
        if len(converted) > MAX_NEW_ORIGIN_POSTS:
            raise ValueError(copy_text("characters.profile_links.one_origin_post"))
    elif text in (None, "", "—", "∅"):
        converted = None
    elif field_name in INTEGER_FIELDS or field_name == "wallet_ryo":
        try:
            converted = int(text)
        except (ValueError, TypeError) as exc:
            raise ValueError(copy_text("dossiers.editing.set_field.text_02")) from exc
    elif field_name in DECIMAL_FIELDS:
        try:
            number = Decimal(text.replace(",", "."))
        except (ValueError, InvalidOperation, AttributeError) as exc:
            raise ValueError(copy_text("dossiers.editing.set_field.text_03")) from exc
        if not number.is_finite():
            raise ValueError(copy_text("dossiers.editing.set_field.text_04"))
        converted = format(number, "f")
    elif field_name in BOOLEAN_FIELDS:
        lowered = str(text).casefold()
        choices = {"да": True, "нет": False, "true": True, "false": False}
        if lowered not in choices:
            raise ValueError(copy_text("dossiers.editing.set_field.text_05"))
        converted = choices[lowered]
    else:
        converted = text
    if isinstance(parent, list):
        parent[int(field)] = converted
    else:
        parent[field] = converted
        if field == "maintenance_chakra_cost" and path.startswith("techniques."):
            parent["maintenance_cost_override"] = converted
        if field == "chakra_control_name":
            parent["chakra_control_stat_id"] = None
        if field == "carrier_size_class":
            parent["equivalent_paper_grade"] = {
                "small": "sheet",
                "medium": "medium",
                "large": "large",
                "huge": "large",
            }.get(converted)
    return DossierSnapshot.from_dict(payload)
