"""Dossier editor collections, field options, and typed input conversion."""

from collections.abc import Sequence

from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_rules import ATTACK_SPEED_LABELS
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_LABELS, SUBTYPE_TYPES, TYPE_LABELS
from sw_bot.modules.dossiers.contracts import BOOLEAN_FIELDS, DossierSnapshot
from sw_bot.modules.dossiers.editing import STAT_LABELS
from sw_bot.modules.dossiers.parser import STAT_CODES, VILLAGES

PAGE_SIZE = 8
COLLECTIONS = (
    ("stats", copy_text("dossier_view._stat_line.text_01"), ("code", "base", "bonus", "temporary")),
    ("classes", copy_text("style.text_02"), ("value",)),
    ("elements", copy_text("fields.text_03"), ("value",)),
    ("features", copy_text("fields.text_04"), ("name", "feature_type", "description", "is_active")),
    ("reputations", copy_text("presentation.text_05"), ("village", "value")),
    (
        "techniques",
        copy_text("presentation.text_43"),
        ("name", "kind", "rank", "status", "training_posts", "description"),
    ),
    (
        "inventory",
        copy_text("fields.text_07"),
        ("name", "quantity", "parent_key", "location", "equipment_slot", "is_container", "description"),
    ),
    ("mission_statistics", copy_text("fields.text_08"), ("rank", "successes", "failures")),
    ("modifications", copy_text("fields.text_09"), ("name", "modification_type", "description", "author")),
    ("genomes", copy_text("display_values.text_19"), ("name", "stage")),
)
OPTIONS = {
    "feature_type": ("unique_talent", "injury", "seal", "curse", "blessing", "title", "other"),
    "kind": ("combat", "social"),
    "technique_type": tuple(TYPE_LABELS),
    "technique_subtype": tuple(SUBTYPE_LABELS),
    "category": ("attack", "defense", "tactical", "flexible"),
    "status": ("known", "learning", "sealed"),
    "location": ("carried", "equipped", "storage"),
    "condition": ("new", "good", "worn", "damaged", "broken"),
    "modification_type": ("technique", "poison", "seal", "enchantment", "craft", "damage", "custom", "other"),
    "placement_kind": ("stored", "mounted", "sealed"),
    "allowed_character": ("self",),
    "equivalent_paper_grade": ("sheet", "medium", "large"),
    "capacity_mode": ("bounded", "unbounded"),
    "technique_specialization": ("attack", "defense", "medical", "sensory"),
}
ITEM_CATEGORIES = (
    "weapon",
    "ammo",
    "armor",
    "clothing",
    "medicine",
    "tool",
    "container",
    "scroll",
    "fuinjutsu",
    "other",
)
ITEM_LABELS = {
    "weapon": copy_text("display_values.text_01"),
    "ammo": copy_text("display_values.text_02"),
    "armor": copy_text("fields.text_13"),
    "clothing": copy_text("display_values.text_04"),
    "medicine": copy_text("display_values.text_05"),
    "tool": copy_text("fields.text_16"),
    "container": copy_text("display_values.text_07"),
    "scroll": copy_text("display_values.text_08"),
    "fuinjutsu": copy_text("display_values.text_09"),
    "other": copy_text("presentation.text_42"),
}


# Each whitelisted field has a separate value contract.
# pylint: disable-next=too-many-branches
def choices_for(snapshot: DossierSnapshot, path: str) -> list[tuple[str, str]]:
    """Offer current snapshot references and translated values for a field."""
    name = path.split(".")[-1]
    if name in BOOLEAN_FIELDS:
        choices = [
            (copy_text("fields.choices_for.text_01"), copy_text("inventory_effects._value.text_02")),
            (copy_text("fields.choices_for.text_03"), copy_text("inventory_effects.compact_effect_blocks.text_02")),
        ]
    elif name == "parent_key":
        choices = [(copy_text("fields.choices_for.text_05"), "—")] + [
            (item["name"], item["key"]) for item in _parent_candidates(snapshot, path)
        ]
    elif name == "source_feature_key":
        choices = [(feature["name"], feature["key"]) for feature in snapshot.features if feature.get("key")]
    elif name == "carrier_size_class":
        choices = [
            (copy_text("display_values.text_35"), "small"),
            (copy_text("display_values.text_36"), "medium"),
            (copy_text("display_values.text_73"), "large"),
            (copy_text("display_values.text_37"), "huge"),
        ]
    elif name == "part_kind":
        choices = [
            (copy_text("display_values.text_26"), "body"),
            (copy_text("display_values.text_27"), "head"),
            (copy_text("display_values.text_28"), "limb"),
        ]
    elif name == "max_technique_rank":
        choices = [(rank, rank) for rank in ("E", "D", "C", "B", "A", "S")]
    elif name == "rank" and not path.startswith("profile"):
        ranks = ("D", "C", "B", "A", "S") if path.startswith("mission_statistics") else ("E", "D", "C", "B", "A", "S")
        choices = [(rank, rank) for rank in ranks]
    elif name == "code":
        choices = [(label, code) for code, label in STAT_LABELS.items()]
    elif name == "village":
        choices = [(VALUE_LABELS[value], value) for value in ("konoha", "suna", "kiri", "iwa", "kumo", "none")]
    elif name == "category" and path.startswith("inventory"):
        choices = [(ITEM_LABELS[value], value) for value in ITEM_CATEGORIES]
    elif name == "technique_subtype":
        row = snapshot.to_dict()
        for part in path.split(".")[:-1]:
            row = row[int(part)] if isinstance(row, list) else row[part]
        parent = row.get("technique_type")
        choices = [
            (label, value)
            for value, label in SUBTYPE_LABELS.items()
            if SUBTYPE_TYPES[value] == parent or value == "craft" and parent in TYPE_LABELS
        ]
    elif name == "attack_speed":
        choices = [(label, value) for value, label in ATTACK_SPEED_LABELS.items()]
    else:
        choices = [(VALUE_LABELS.get(value, value), value) for value in OPTIONS.get(name, ())]
    return choices


async def reference_choices_for(
    services, telegram_id: int, snapshot: DossierSnapshot, path: str
) -> list[tuple[str, str]]:
    """Populate control kinds with readable names instead of asking for database IDs."""
    if path.endswith(".chakra_control_name"):
        controls = await services.catalogs.search_entries(telegram_id=telegram_id, kind="chakra_control", limit=50)
        return [(row["name"], row["name"]) for row in controls]
    return choices_for(snapshot, path)


def _parent_candidates(snapshot: DossierSnapshot, path: str) -> list[dict]:
    """Offer concrete hosts for the selected channel, keeping the item out of its own parents."""
    parts = path.split(".")
    index = int(parts[1]) if len(parts) > 2 and parts[1].isdigit() else None
    selected = snapshot.inventory[index] if index is not None and index < len(snapshot.inventory) else {}
    placement = selected.get("placement_kind")
    candidates = []
    for item in snapshot.inventory:
        if item.get("key") == selected.get("key"):
            continue
        physical = item.get("is_container")
        sealing = item.get("sealing_profile") is not None
        mounted = item.get("mount_host") is not None
        permitted = mounted if placement == "mounted" else (physical or sealing) if placement == "sealed" else physical
        if placement is None:
            permitted = physical or sealing or mounted
        if permitted:
            candidates.append(item)
    return candidates


def converted_text(snapshot: DossierSnapshot, path: str, text: str, choices: Sequence[tuple[str, str]]) -> str:
    """Accept displayed labels as input while persisting canonical field values."""
    for label, value in choices:
        if text.casefold() == str(label).casefold():
            return value
    if path.endswith(".code"):
        return STAT_CODES.get(text.casefold(), text)
    if path.endswith(".village"):
        return VILLAGES.get(text.casefold(), text)
    if path.endswith(".parent_key") and text != "—":
        matches = [
            item["key"] for item in _parent_candidates(snapshot, path) if item["name"].casefold() == text.casefold()
        ]
        if len(matches) == 1:
            return matches[0]
    return text
