"""Bounded sections, entries, and field groups for review corrections."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256

from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES
from sw_bot.interfaces.telegram.review_checks import issue_parts
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.technique_order import rank_order
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import LABELS, STAT_LABELS, EditableField, editable_fields

EDITOR_PAGE_SIZE = 7
_COLLECTIONS_BY_CATEGORY = {
    "overview": ("profile", "classes", "elements"),
    "equipment": ("wallet_ryo", "inventory"),
    "combat": ("techniques",),
    "social": ("techniques",),
    "stats": ("stats",),
    "statistics": ("reputations", "battle_statistics", "mission_statistics"),
    "features": ("features",),
}
_SINGLE_ENTRY_LABELS = {
    "profile": copy_text("presentation.text_01"),
    "wallet_ryo": copy_text("presentation.text_08"),
    "battle_statistics": copy_text("review_editor.editor_entries.text_04"),
}
_INVENTORY_FIELD_GROUPS = {
    "mount_host": copy_text("review_editor._group.text_07"),
    "modifications": copy_text("review_editor._group.text_08"),
    **dict.fromkeys(
        ("parent_key", "location", "placement_kind", "equipment_slot", "compartment_index"),
        copy_text("review_editor._group.text_09"),
    ),
    **dict.fromkeys(("name", "catalog_name", "quantity", "description"), copy_text("review_editor._group.text_10")),
}
_TECHNIQUE_FIELD_GROUPS = {
    **dict.fromkeys(
        ("activation_chakra_cost", "maintenance_chakra_cost"),
        copy_text("review_editor._group.text_12"),
    ),
    **dict.fromkeys(("status", "training_posts"), copy_text("review_editor._group.text_13")),
}


@dataclass(frozen=True)
class EditorEntry:
    """One character-facing entry, independent of its number of stored fields."""

    prefix: str
    label: str
    category: str


def issue_fingerprint(issue: str) -> str:
    """Detect replaced catalog checks even when the review revision is unchanged."""
    return sha256(issue.encode()).hexdigest()[:8]


def is_catalog_issue(issue: str) -> bool:
    """Recognize catalog confirmation checks without guessing their replacement data."""
    message = issue_parts(issue)[1].casefold()
    return "справочн" in message or "подтвердите соответствие" in message


def _affected_entries(issues: Sequence[str]) -> set[str]:
    """Index the entry paths affected by review issues, including nested fields."""
    affected = set()
    for path, _ in map(issue_parts, issues):
        while path:
            affected.add(path)
            path, _, _ = path.rpartition(".")
    return affected


def editor_entries(snapshot: Mapping, category: str, issues: Sequence[str]) -> list[EditorEntry]:
    """Return one selectable row per item, technique, stat, or small profile block."""
    if category not in _COLLECTIONS_BY_CATEGORY:
        raise ValueError(copy_text("review_editor.editor_entries.text_01"))
    result = []
    for section in _COLLECTIONS_BY_CATEGORY[category]:
        value = snapshot.get(section)
        if label := _SINGLE_ENTRY_LABELS.get(section):
            result.append(EditorEntry(section, label, category))
            continue
        for index, row in enumerate(value or ()):
            if isinstance(row, Mapping):
                if section == "techniques" and row.get("kind") not in (None, category):
                    continue
                label = row.get("name") or STAT_LABELS.get(row.get("code")) or row.get("village") or row.get("rank")
                if section == "techniques" and row.get("kind") is None:
                    label = copy_text("review_editor.editor_entries.text_05", value=label or "Техника")
            else:
                label = str(row)
            result.append(
                EditorEntry(
                    f"{section}.{index}",
                    normalize_name(str(label or copy_text("review_editor.editor_entries.text_06", value=index + 1))),
                    category,
                )
            )
    if category in {"combat", "social"}:
        return sorted(
            result,
            key=lambda entry: rank_order(snapshot["techniques"][int(entry.prefix.split(".")[1])]),
        )
    affected = _affected_entries(issues)
    return sorted(result, key=lambda entry: entry.prefix not in affected)


def entry_for_path(snapshot: Mapping, path: str, issues: Sequence[str]) -> EditorEntry | None:
    """Locate a validation issue in the same seven sections used for reading."""
    return next(
        (
            entry
            for category in DOSSIER_CATEGORIES
            for entry in editor_entries(snapshot, category, issues)
            if path == entry.prefix or path.startswith(entry.prefix + ".")
        ),
        None,
    )


def _group(path: str, prefix: str) -> str:
    """Classify a field by the editor screen responsible for its semantics."""
    relative = path.removeprefix(prefix).lstrip(".")
    head, _, leaf = relative.partition(".")
    if prefix.startswith("inventory."):
        if head == "sealing_profile":
            return _sealing_profile_group(leaf)
        if head == "sealed_technique":
            return (
                copy_text("review_editor._group.text_05")
                if leaf.startswith("sealing_technique")
                else copy_text("review_editor._group.text_06")
            )
        return _INVENTORY_FIELD_GROUPS.get(head) or copy_text("review_editor._group.text_11")
    if prefix.startswith("techniques."):
        return _TECHNIQUE_FIELD_GROUPS.get(head) or copy_text("review_editor._group.text_14")
    return copy_text("review_editor._group.text_15")


def _sealing_profile_group(field: str) -> str:
    """Separate operation, permissions and capacity from the sealing carrier identity."""
    if field.startswith("sealing_technique"):
        return copy_text("review_editor._group.text_01")
    if field.startswith(("allows_", "supports_")):
        return copy_text("review_editor._group.text_02")
    if field in {"capacity", "capacity_mode", "compartment_count", "max_occupants"}:
        return copy_text("review_editor._group.text_03")
    return copy_text("review_editor._group.text_04")


def entry_fields(snapshot: Mapping, entry: EditorEntry) -> tuple[EditableField, ...]:
    """Keep the domain whitelist as the only source of editable paths."""
    return tuple(
        field
        for field in editable_fields(DossierSnapshot.from_dict(dict(snapshot)))
        if field.path == entry.prefix or field.path.startswith(entry.prefix + ".")
    )


def field_groups(snapshot: Mapping, entry: EditorEntry, issues: Sequence[str]) -> dict[str, list[EditableField]]:
    """Prioritize required fields before offering optional, bounded groups."""
    fields = entry_fields(snapshot, entry)
    issue_paths = {path for path, _ in map(issue_parts, issues)}
    groups = defaultdict(list)
    for field in fields:
        groups[_group(field.path, entry.prefix)].append(field)
    required = [field for field in fields if field.path in issue_paths]
    return ({"Требует исправления": required} if required else {}) | dict(groups)


def field_label(field: EditableField, entry: EditorEntry) -> str:
    """Show the local field name; its entry already appears in the screen title."""
    if ".modifications." in field.path:
        return field.label.split(" · ", 2)[-1]
    if entry.prefix in {"classes", "elements"} or field.path == entry.prefix:
        return entry.label
    return (
        copy_text("dossier_view._overview.text_01")
        if field.path == "profile.name"
        else LABELS.get(field.path.split(".")[-1], field.label)
    )
