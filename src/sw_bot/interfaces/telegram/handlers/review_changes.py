"""Compact, named changes shared by the Telegram and Mini App review screens."""

from collections.abc import Mapping

from sw_bot.interfaces.telegram.inventory_effects import InventoryEffectPresenter

from .form_common import describe, named_effect

_VALUE_FIELDS = {
    "status": "Статус",
    "training_posts": "Тренировочные посты",
    "is_active": "В досье",
    "feature_type": "Тип особенности",
    "name": "Название",
    "description": "Описание",
}
_COUNTER_FIELDS = {
    "wallet": "Баланс, рё",
    "statistics": "Количество",
    "reputation": "Репутация",
    "technique": "Тренировочные посты",
    "element": "Стадия",
}


def stored_section_changes(request):
    """Read the exact submitted values from current and legacy section editors."""
    groups = {}
    for row in request.payload.get("player_section_changes", ()):
        title, separator, label = row["label"].partition(" · ")
        if not separator:
            label = "Изменение"
        groups.setdefault(title, []).append({"label": label, "before": row["before"], "after": row["after"]})
    return [{"title": title, "rows": rows} for title, rows in groups.items()]


def _named_values(before, after, scalar_label):
    """Extract changed values from scalars or the small known projections."""
    if not isinstance(before, Mapping) and not isinstance(after, Mapping):
        return (
            [] if before == after else [{"label": scalar_label, "before": describe(before), "after": describe(after)}]
        )
    before = before or {}
    after = after or {}
    return [
        {"label": _VALUE_FIELDS[key], "before": describe(before.get(key)), "after": describe(after.get(key))}
        for key in dict.fromkeys((*before, *after))
        if key in _VALUE_FIELDS and before.get(key) != after.get(key)
    ]


async def effect_review(services, telegram_id, card):
    """Use the current reviewer draft or the immutable decided state where available."""
    request = card.request
    effects = request.effects if request.status == "approved" else card.effects
    original = request.payload.get("effects", ())
    # Older section requests already hold the exact human-readable diff. It is
    # valid for the submitted effects, never for a moderator's replacement.
    saved = stored_section_changes(request)
    if (
        saved
        and tuple(effects) == tuple(original)
        and not any(change["effect"]["kind"] == "inventory" for change in card.effect_changes)
    ):
        return saved

    if not card.effect_changes:
        planned = [(effect, None) for effect in effects]
    else:
        planned = [(change["effect"], change) for change in card.effect_changes]
        if request.status == "approved":
            planned.extend((effect, None) for effect in effects if effect["kind"] != "inventory")
    inventory = await InventoryEffectPresenter.load(services, telegram_id, [effect for effect, _ in planned])
    groups = []
    for effect, change in planned:
        kind = effect["kind"]
        if kind == "inventory" and change:
            group = await inventory.comparison(change)
            if group["rows"]:
                groups.append(group)
            continue
        if kind == "inventory":
            _, _, note = (await inventory.effect(effect)).partition("\n")
            title, _, note = note.partition("\n")
            groups.append({"character": inventory.characters[effect["character_id"]], "title": title, "note": note})
            continue
        names = await named_effect(services, telegram_id, effect)
        character = names.pop("character")
        title = next(
            (
                str(names[key])
                for key in ("stat", "feature", "class", "technique", "element", "Показатель", "village", "name")
                if names.get(key)
            ),
            describe(kind),
        )
        if effect.get("mission_rank"):
            title += f" · ранг {effect['mission_rank']}"
        label = describe(effect["component"]) if kind == "stat" else _COUNTER_FIELDS.get(kind, "Значение")
        rows = _named_values(change["before"], change["after"], label) if change else []
        if rows:
            groups.append({"character": character, "title": title, "rows": rows})
        elif not change:
            note = describe(
                {
                    key: value
                    for key, value in names.items()
                    if key
                    in {
                        "action",
                        "amount_ryo",
                        "delta",
                        "stage",
                        "Стадия",
                        "training_posts_delta",
                        "initial_training_posts",
                        "learning_status",
                        "description",
                    }
                }
            )
            groups.append({"character": character, "title": title, "note": note})
    return _coalesce(groups)


def _coalesce(groups):
    """Fold indistinguishable changes without losing the number of affected instances."""
    grouped = {}
    for group in groups:
        key = (
            group.get("character"),
            group["title"],
            group.get("note"),
            tuple((row["label"], row["before"], row["after"]) for row in group.get("rows", ())),
        )
        previous = grouped.get(key)
        if previous is None:
            grouped[key] = {**group, "count": 1}
        else:
            previous["count"] += 1
    return list(grouped.values())


def review_change_text(groups, subject=None, *, explicit_values=False):
    """Format the comparisons without repeating the subject on every item."""
    previous_character = subject
    result = []
    for group in groups:
        lines = []
        if (character := group.get("character")) and character != previous_character:
            lines.append(character)
            previous_character = character
        lines.append(group["title"] + (f" ×{group['count']}" if group.get("count", 1) > 1 else ""))
        for row in group.get("rows", ()):
            before, after = row["before"], row["after"]
            if explicit_values:
                before, after = f"До: {before}", f"После: {after}"
            lines.append(f"• {row['label']} — {before} → {after}")
        if note := group.get("note"):
            lines.append(note)
        result.append("\n".join(lines))
    return "\n\n".join(result)
