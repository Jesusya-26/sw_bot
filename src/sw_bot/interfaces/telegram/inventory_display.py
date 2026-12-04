"""Project inventory titles, annotations, and equivalent leaves for display."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from sw_bot.interfaces.telegram.display_names import normalize_name
from sw_bot.messages import text as copy_text
from sw_bot.modules.inventory.grouping import group_inventory

_TECHNIQUE_CLAUSE = copy_text("inventory_display.text_01")
_TECHNIQUE_SUFFIX = re.compile(
    rf"\s+(?:[сc]|со)\s+{_TECHNIQUE_CLAUSE}" r"(?:\s+и\s+(?:(?:запечатанной|ремесленной)\s+)?техникой\s*«[^»]+»)*\s*$",
    re.IGNORECASE,
)
_SOURCE_QUANTITY = re.compile(r"\s*[×xх]\s*\d+(?:[.,]\d+)?(?:\s*\([\d.,]+\))?\s*$")


def item_display_name(item: Mapping) -> str:
    """Remove only an explicit quoted technique suffix from the chosen item name."""
    name = str(item.get("name") or copy_text("dossier_view._text.text_01"))
    return normalize_name(_TECHNIQUE_SUFFIX.sub("", name).strip())


def craft_techniques(item: Mapping) -> list[dict]:
    """Recognize both current craft records and the former unqualified technique kind."""
    techniques = [
        dict(modification)
        for modification in item.get("modifications") or []
        if isinstance(modification, Mapping) and modification.get("modification_type") in {"craft", "technique"}
    ]
    name = str(item.get("name") or "")
    suffix = _TECHNIQUE_SUFFIX.search(name)
    has_seal = bool(item.get("sealed_technique")) or any(
        isinstance(modification, Mapping) and modification.get("modification_type") == "seal"
        for modification in item.get("modifications") or []
    )
    # Structured effects take precedence over stale compound titles in imported snapshots.
    if not techniques and not has_seal and suffix and (suffix.group("kind") or "").casefold() != "запечатанной":
        techniques.append(
            next(
                (
                    dict(value)
                    for value in item.get("modifications") or []
                    if isinstance(value, Mapping) and value.get("name") == suffix.group("name")
                ),
                {"name": suffix.group("name")},
            )
        )
    return techniques


def _heading_name(value: str) -> str:
    """Normalize equivalent material names for source-line matching."""
    value = item_display_name({"name": value}).casefold()
    return re.sub(r"\bчп\s+(?:металла|стали|материала)\b", "чп материал", value)


def inventory_source_notes(item: Mapping, value) -> list[str]:
    """Suppress recognized source rows while retaining independently written annotations."""
    values = value if isinstance(value, (list, tuple)) else [value]
    notes = []
    for entry in values:
        for source_line in str(entry or "").splitlines():
            line = source_line.strip()
            heading = line.lstrip("•-* ")
            quantity = _SOURCE_QUANTITY.search(heading)
            if quantity:
                # This is an archived import row, not an extra definition of the linked item.
                # A different source spelling must not reappear after canonical catalog mapping.
                if source_line == str(entry or "").splitlines()[0]:
                    continue
                source_name = heading[: quantity.start()].strip()
                if _heading_name(source_name) == _heading_name(item_display_name(item)):
                    continue
                filling = item.get("sealed_technique") or {}
                reference = filling.get("technique") or {}
                payload = re.fullmatch(r"техника\s*«([^»]+)»", source_name, re.IGNORECASE)
                if payload:
                    payload_name = re.sub(r"\s*\[[EDCBASЕВСА]\]\s*$", "", payload.group(1), flags=re.IGNORECASE)
                    if (
                        normalize_name(payload_name).casefold()
                        == normalize_name(str(reference.get("name") or "")).casefold()
                    ):
                        continue
            if line:
                notes.append(line)
    return notes


def technique_reference_name(reference: Mapping) -> str:
    """Display the reference's explicit rank once, including legacy names with a rank suffix."""
    name = normalize_name(str(reference.get("name") or copy_text("dossier_view._text.text_01")))
    rank = reference.get("rank")
    return f"{name} [{rank}]" if rank and not re.search(r"\[[^\]]+\]\s*$", name) else name


@dataclass(frozen=True)
class InventoryTechniqueView:
    """Keep an attached technique's identity, attribution and storage role together."""

    reference: Mapping
    kind: str
    annotations: tuple[str, ...] = ()
    consumed_notes: frozenset[str] = frozenset()
    sealing_technique: Mapping | None = None
    remaining_uses: int | None = 1


_ATTRIBUTION = re.compile(
    r"^(Владелец(?: ремесленной| запечатанной)? техники|Автор(?: запечатывания)?):\s*(.+)$", re.IGNORECASE
)


def _source_annotations(item: Mapping) -> list[str]:
    """Read supplementary source notes attached to one inventory item."""
    return inventory_source_notes(item, item.get("description"))


def _matching_seal(item: Mapping, reference: Mapping) -> Mapping:
    """Find the legacy modification that describes the same sealed technique."""
    name = technique_reference_name(reference).casefold()
    return next(
        (
            value
            for value in item.get("modifications") or []
            if isinstance(value, Mapping)
            and value.get("modification_type") == "seal"
            and technique_reference_name(value).casefold() == name
        ),
        {},
    )


def _attribution_notes(item: Mapping, modification: Mapping, *, include_item: bool = True) -> list[str]:
    """Collect deduplicated authorship notes for this item and technique."""
    notes = inventory_source_notes(item, (modification.get("properties") or {}).get("source_notes"))
    return list(dict.fromkeys([*notes, *(_source_annotations(item) if include_item else [])]))


def _technique_attribution(kind: str, notes: Sequence[str], author: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """Use resolved authors only; retain source signatures outside the rendered card."""
    consumed = frozenset(
        {
            *(note for note in notes if _ATTRIBUTION.fullmatch(note)),
            copy_text("inventory_display._technique_attribution.text_01", author=author),
        }
    )
    label = (
        copy_text("inventory_display._technique_attribution.text_02")
        if kind == "craft"
        else copy_text("inventory_display._technique_attribution.text_03")
    )
    return (f"{label}: {author}",), consumed


def inventory_author(reference: Mapping, prefix: str = "author") -> str:
    """Format a real character and the skill snapshot, never a legacy signature."""
    if reference.get(f"{prefix}_character_id") is None or not reference.get(f"{prefix}_name"):
        return "???"
    ninjutsu = reference.get(f"{prefix}_ninjutsu")
    return copy_text(
        "inventory_display.inventory_author.text_01",
        value=normalize_name(reference[f"{prefix}_name"]),
        value_2=_decimal_text(ninjutsu),
    )


def modification_author(reference: Mapping) -> str | None:
    """Omit optional attribution when no creator was recorded for a modification."""
    if not any(reference.get(field) for field in ("author_character_id", "author_label", "author")):
        return None
    return inventory_author(reference)


def inventory_techniques(item: Mapping) -> tuple[InventoryTechniqueView, ...]:
    """Project craft, sealed payloads and storage operations without changing their records."""
    result = []
    crafts = craft_techniques(item)
    for reference in crafts:
        notes = _attribution_notes(item, reference, include_item=len(crafts) == 1)
        annotations, consumed = _technique_attribution(
            "craft",
            notes,
            inventory_author(reference),
        )
        owner = inventory_author(reference, "technique_owner")
        if owner:
            annotations = tuple(
                dict.fromkeys([copy_text("inventory_display.inventory_techniques.text_01", owner=owner), *annotations])
            )
        result.append(InventoryTechniqueView(reference, "craft", annotations, consumed))
    filling = item.get("sealed_technique") or {}
    profile = item.get("sealing_profile") or {}
    if isinstance(filling.get("technique"), Mapping):
        seal = _matching_seal(item, filling["technique"])
        notes = _attribution_notes(item, seal)
        annotations, consumed = _technique_attribution(
            "sealed",
            notes,
            inventory_author(filling, "sealed_by"),
        )
        owner = inventory_author(filling, "technique_owner")
        if owner:
            annotations = tuple(
                dict.fromkeys([copy_text("inventory_display.inventory_techniques.text_02", owner=owner), *annotations])
            )
        if filling.get("is_artisan_prepared") is True:
            annotations = (*annotations, copy_text("artisan_seal.label"))
        result.append(
            InventoryTechniqueView(
                filling["technique"],
                "sealed",
                annotations,
                consumed,
                filling.get("sealing_technique") or profile.get("sealing_technique"),
                filling.get("remaining_uses", 1),
            )
        )
    elif isinstance(profile.get("sealing_technique"), Mapping):
        seal = _matching_seal(item, profile["sealing_technique"])
        notes = _attribution_notes(item, seal)
        annotations, consumed = _technique_attribution(
            "storage",
            notes,
            inventory_author(seal),
        )
        owner = inventory_author(seal, "technique_owner")
        annotations = (copy_text("inventory_display.inventory_techniques.text_03", owner=owner), *annotations)
        result.append(InventoryTechniqueView(profile["sealing_technique"], "storage", annotations, consumed))
    return tuple(result)


def is_technique_modification(item: Mapping, modification: Mapping) -> bool:
    """Recognize structured effects and a named legacy craft suffix without hiding other changes."""
    kind = modification.get("modification_type")
    if kind in {"craft", "technique"}:
        return True
    if kind == "seal":
        references = (
            (item.get("sealed_technique") or {}).get("technique"),
            (item.get("sealing_profile") or {}).get("sealing_technique"),
        )
        return any(
            isinstance(reference, Mapping) and _matching_seal(item, reference) == modification
            for reference in references
        )
    return kind is None and any(
        reference.get("name") == modification.get("name") for reference in craft_techniques(item)
    )


def inventory_item_notes(item: Mapping, value) -> list[str]:
    """Exclude only source annotations already assigned to a displayed attached technique."""
    consumed = set().union(*(technique.consumed_notes for technique in inventory_techniques(item)))
    return [note for note in inventory_source_notes(item, value) if note not in consumed]


def inventory_technique_contents(item: Mapping, *, descriptions: bool = False, owner_lines=None) -> list[str]:
    """Render embedded effects as named contents without physical quantities or weights."""
    lines = []
    for technique in inventory_techniques(item):
        if technique.kind == "craft":
            effect = copy_text("inventory_display.inventory_technique_contents.text_01")
        elif technique.kind == "storage":
            effect = copy_text("inventory_display.inventory_technique_contents.text_02")
        else:
            remaining = technique.remaining_uses
            uses = (
                copy_text("inventory_display.inventory_technique_contents.text_03")
                if remaining is None
                else (
                    copy_text("inventory_display.inventory_technique_contents.text_04")
                    if remaining == 1
                    else copy_text("inventory_display.inventory_technique_contents.text_05", remaining=remaining)
                )
            )
            effect = copy_text("inventory_display.inventory_technique_contents.text_06", uses=uses)
        lines.append(f"  • {technique_reference_name(technique.reference)} — {effect}")
        if descriptions and technique.reference.get("description"):
            lines.append(f"    {technique.reference['description']}")
        if owner_lines is not None and technique.kind in {"craft", "sealed"}:
            modification = technique.reference.get("item_modification_id") if technique.kind == "craft" else None
            ids = item.get("_instance_ids", ())
            if len(ids) == 1 and (technique.kind == "sealed" or modification):
                owner_lines.update(
                    (len(lines) + index, (ids[0], modification))
                    for index, note in enumerate(technique.annotations)
                    if note.startswith("Владелец техники:")
                )
        lines.extend(f"    {note}" for note in technique.annotations)
        if technique.sealing_technique:
            lines.append(
                copy_text(
                    "inventory_display.inventory_technique_contents.text_07",
                    value=technique_reference_name(technique.sealing_technique),
                )
            )
    return lines


def grouped_inventory_leaves(items: Sequence[Mapping]) -> list[dict]:
    """Return display groups with exact ``_instance_ids`` for reviewed bulk choices.

    Groups have matching placement, catalog definition and instance state. Containers
    remain concrete entries; no IDs are inferred for legacy import-only rows.
    """
    return group_inventory(items)


def inventory_usage_text(item: Mapping, *, kinds: set[str] | None = None) -> str:
    """Keep each container capacity's unit and compartment explicit in its heading."""
    labels = {
        ("physical", "weight"): copy_text("inventory_display.inventory_usage_text.text_01"),
        ("sealing", "weight"): copy_text("inventory_display.inventory_usage_text.text_02"),
        ("physical", "projectile"): copy_text("inventory_display.inventory_usage_text.text_03"),
        ("sealing", "projectile"): copy_text("inventory_display.inventory_usage_text.text_04"),
        ("mounts", "slot"): copy_text("inventory_display.inventory_usage_text.text_05"),
        ("techniques", "technique"): copy_text("import_issues.text_06"),
        ("occupants", "character"): copy_text("inventory_display.inventory_usage_text.text_07"),
    }
    parts = []
    for channel in (item.get("usage") or {}).get("channels", []):
        if kinds is not None and channel["kind"] not in kinds:
            continue
        label = labels.get((channel["kind"], channel["unit"]), channel["unit"])
        if channel.get("compartment_index") is not None:
            label += copy_text(
                "inventory_display.inventory_usage_text.text_08", compartment_index=channel["compartment_index"]
            )
        parts.append(f"{label} {load_fraction(channel)}")
    return "; ".join(parts)


def sealed_technique_usage_text(item: Mapping) -> str:
    """Show one occupied capacity, avoiding a duplicate technique-slot counter."""
    channels = [
        channel
        for channel in (item.get("usage") or {}).get("channels", [])
        if channel["kind"] == "sealing" and channel["unit"] == "weight"
    ]
    if not channels:
        return inventory_usage_text(item, kinds={"techniques"})
    return "; ".join(
        load_fraction(channel)
        + (
            copy_text(
                "inventory_display.sealed_technique_usage_text.text_01", compartment_index=channel["compartment_index"]
            )
            if channel.get("compartment_index") is not None
            else ""
        )
        for channel in channels
    )


def _decimal_text(value) -> str:
    """Render an optional decimal value for compact inventory labels."""
    if value is None:
        return "?"
    number = Decimal(str(value))
    return format(number, "f").rstrip("0").rstrip(".") if number % 1 else str(int(number))


def load_fraction(load: Mapping, capacity=None) -> str:
    """Represent incomplete loads as a lower bound, never a measured zero."""
    used = load.get("used", Decimal(0))
    complete = load.get("complete", False)
    value = _decimal_text(used) if complete else (f"≥{_decimal_text(used)}" if used else "?")
    limit = capacity if capacity is not None else load.get("capacity")
    limit_text = "∞" if load.get("capacity_mode") == "unbounded" else _decimal_text(limit)
    return f"{value}/{limit_text}" + (copy_text("inventory_display.load_fraction.text_01") if not complete else "")


def inventory_carried_heading(summary: Mapping) -> str:
    """Put the carried load beside its inventory location, including unknown weight."""
    return (
        copy_text("inventory_display.inventory_carried_heading.text_01")
        + load_fraction(summary["carried"], Decimal(100))
        + "):"
    )


def inventory_burden_text(summary: Mapping) -> str:
    """Explain overload separately without repeating the carried load fraction."""
    consequence = {
        "slowed": copy_text("inventory_display.inventory_burden_text.text_01"),
        "immobile": copy_text("inventory_display.inventory_burden_text.text_02"),
    }.get(summary["burden"])
    return copy_text("inventory_display.inventory_burden_text.text_03", consequence=consequence) if consequence else ""
