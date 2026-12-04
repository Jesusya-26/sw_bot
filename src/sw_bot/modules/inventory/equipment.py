"""Resolve catalog wearability and exclusive equipment groups for a final loadout."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

from sw_bot.messages import text as copy_text

GROUP_LABELS = {
    "helmet": copy_text("equipment.group.helmet"),
    "armor": copy_text("equipment.group.armor"),
    "backpack": copy_text("equipment.group.backpack"),
    "eyewear": copy_text("equipment.group.eyewear"),
    "respirator": copy_text("equipment.group.respirator"),
    "outfit": copy_text("equipment.group.outfit"),
    "weights": copy_text("equipment.group.weights"),
}


def equipment_rule(template_id, definitions):
    """Inherit each unspecified fact independently; unknown permission denies wearing."""
    wearable, group, seen = None, None, set()
    while template_id is not None and template_id not in seen:
        seen.add(template_id)
        definition = definitions.get(template_id)
        if definition is None:
            break
        if wearable is None:
            wearable = definition.get("is_wearable")
        if group is None:
            group = definition.get("equipment_group")
        template_id = definition.get("base_template_id")
    return wearable is True, group


def equipment_issues(items, definitions):
    """Return item keys and readable errors, counting only active worn root instances."""
    issues, groups = [], defaultdict(list)
    for item in items:
        if (
            item.get("retired_at") is not None
            or item.get("parent_item_id") is not None
            or item.get("location") != "equipped"
        ):
            continue
        key = item.get("inventory_item_id", item.get("key"))
        name = item.get("catalog_name") or item.get("name") or copy_text("import_issues._objects.text_01")
        wearable, group = equipment_rule(item.get("item_template_id"), definitions)
        if not wearable:
            issues.append((key, copy_text("equipment.not_wearable", name=name)))
            continue
        try:
            singleton = not isinstance(item.get("quantity"), bool) and Decimal(str(item.get("quantity"))) == 1
        except (InvalidOperation, ValueError):
            singleton = False
        if not singleton:
            issues.append((key, copy_text("equipment.singleton", name=name)))
        if group is not None:
            if group not in GROUP_LABELS:
                issues.append((key, copy_text("equipment.invalid_group", name=name)))
            else:
                groups[item.get("character_id"), group].append((key, name))
    for (_, group), entries in groups.items():
        if len(entries) > 1:
            issues.append(
                (
                    entries[-1][0],
                    copy_text(
                        "equipment.group_limit", group=GROUP_LABELS[group], names=", ".join(name for _, name in entries)
                    ),
                )
            )
    return issues


def equipment_database_error(error):
    """Translate stable SQL guard markers without exposing queries or another dossier."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        message = str(error)
        if "inventory_unique_item_owner" in message:
            return copy_text("item_proposal.private_denied")
        for group, label in GROUP_LABELS.items():
            if f"equipment_group_limit:{group}" in message:
                return copy_text("equipment.concurrent_limit", group=label)
        if "equipment_not_wearable" in message:
            return copy_text("equipment.database_not_wearable")
        if "equipment_singleton" in message:
            return copy_text("equipment.database_singleton")
        error = error.__cause__ or error.__context__
    return None
