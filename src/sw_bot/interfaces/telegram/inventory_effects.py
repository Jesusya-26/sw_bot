"""Named equipment effects and compact snapshots for player and reviewer cards."""

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.display_values import value_label
from sw_bot.interfaces.telegram.inventory_display import (
    group_inventory,
    inventory_technique_contents,
    item_display_name,
    technique_reference_name,
)
from sw_bot.interfaces.telegram.presentation import VALUE_LABELS
from sw_bot.messages import text as copy_text

_FIELDS = {
    "quantity": copy_text("inventory_effects.text_01"),
    "equipment_slot": copy_text("inventory_effects.text_02"),
    "condition": copy_text("inventory_effects.text_03"),
    "durability": copy_text("inventory_effects.text_04"),
    "is_deployed": copy_text("inventory_effects.text_05"),
    "compartment_index": copy_text("inventory_effects.text_06"),
}
_FILLING_LABELS = {
    "technique_owner": "Владелец техники",
    "sealed_by": "Кто запечатал",
}


def compact_effect_blocks(blocks):
    """Collapse repeated inventory text while retaining every other effect's layout."""
    result, inventory_groups = [], {}
    for kind, text in blocks:
        if kind == "inventory" and text in inventory_groups:
            result[inventory_groups[text]][1] += 1
        else:
            if kind == "inventory":
                inventory_groups[text] = len(result)
            result.append([text, 1])
    return "\n\n".join(
        text + (copy_text("inventory_effects.compact_effect_blocks.text_01", count=count) if count > 1 else "")
        for text, count in result
    ) or copy_text("inventory_effects.compact_effect_blocks.text_02")


def _value(value, field=None):
    """Format a nullable inventory value using field labels and normalized decimals."""
    if value is None:
        return copy_text("dossier_view._text.text_01")
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return format(number, "f").rstrip("0").rstrip(".") if number % 1 else str(int(number))
    except InvalidOperation:
        pass
    return str(VALUE_LABELS.get(value, value_label(value, field)))


class InventoryEffectPresenter:
    """Load each character once and retain exact retired-instance identities."""

    def __init__(self, services, telegram_id):
        """Initialize the lookup caches scoped to one effect presentation."""
        self.services = services
        self.telegram_id = telegram_id
        self.characters = {}
        self.items = {}
        self.catalogs = {}

    @classmethod
    async def load(cls, services, telegram_id, effects):
        """Load the involved characters and retain current and retired item identities."""
        presenter = cls(services, telegram_id)
        character_ids = dict.fromkeys(effect["character_id"] for effect in effects if effect.get("kind") == "inventory")
        for character_id in character_ids:
            dossier = await services.character_queries.get_dossier(
                telegram_id=telegram_id, character_id=character_id, sections=("inventory",)
            )
            presenter.characters[character_id] = dossier.name
            try:
                inventory = await services.inventory_changes.get_inventory(
                    telegram_id=telegram_id, character_id=character_id, include_retired=True
                )
                items = inventory["items"]
            except ApplicationValidationError:
                # Authorized historical dossiers remain readable after the character retires.
                items = dossier.sections.get("inventory") or []
            presenter.items[character_id] = {row["inventory_item_id"]: row for row in items}
        return presenter

    async def _catalog(self, kind, entry_id):
        """Resolve a display reference once for the lifetime of this presenter."""
        key = (kind, entry_id)
        if key not in self.catalogs:
            try:
                self.catalogs[key] = await self.services.catalogs.get_entry(
                    telegram_id=self.telegram_id, kind=kind, entry_id=entry_id
                )
            except ApplicationValidationError:
                self.catalogs[key] = {"name": copy_text("inventory_effects.InventoryEffectPresenter._catalog.text_01")}
        return self.catalogs[key]

    async def _name(self, character_id, row):
        """Use the concrete item name or fall back to its catalog reference."""
        current = self.items.get(character_id, {}).get(row.get("inventory_item_id"))
        template_id = row.get("item_template_id")
        if current and (template_id is None or current.get("item_template_id") == template_id):
            return item_display_name(current)
        if template_id is not None:
            return item_display_name(await self._catalog("item", template_id))
        return item_display_name(row)

    def _placement(self, character_id, row):
        """Describe the item's top-level location or its relationship to a parent."""
        parent_id = row.get("parent_item_id")
        if parent_id is not None:
            parent = self.items.get(character_id, {}).get(parent_id)
            parent_name = (
                item_display_name(parent)
                if parent
                else copy_text("inventory_effects.InventoryEffectPresenter._placement.text_01")
            )
            verb = {
                "mounted": copy_text("inventory_effects.InventoryEffectPresenter._placement.text_02"),
                "sealed": copy_text("inventory_effects.InventoryEffectPresenter._placement.text_03"),
            }.get(row.get("placement_kind"), copy_text("inventory_effects.InventoryEffectPresenter._placement.text_04"))
            return f"{verb} «{parent_name}»"
        location = row.get("location")
        return _value(location, "location")

    async def _fields(self, character_id, row):
        """Render present inventory attributes, including the referenced sealing technique."""
        lines = []
        if "parent_item_id" in row or row.get("location") is not None:
            lines.append(
                copy_text("inventory_effects.InventoryEffectPresenter._fields.text_01")
                + self._placement(character_id, row)
            )
        for field, label in _FIELDS.items():
            if field in row:
                lines.append(f"{label}: {_value(row[field], field)}")
        if row.get("sealing_technique_id") is not None:
            technique = await self._catalog("combat", row["sealing_technique_id"])
            lines.append(
                copy_text("inventory_effects.InventoryEffectPresenter._fields.text_02")
                + technique_reference_name(technique)
            )
        return lines

    async def effect(self, effect):
        """Format the intended inventory operation before approval."""
        character_id = effect["character_id"]
        action = effect["action"]
        item = self.items.get(character_id, {}).get(effect.get("inventory_item_id"), {})
        reference = {
            **item,
            **({"item_template_id": effect["item_template_id"]} if effect.get("item_template_id") else {}),
        }
        name = await self._name(character_id, reference)
        quantity = effect.get("quantity")
        if action == "remove" and quantity is None:
            quantity = item.get("quantity")
        verb = {
            "add": copy_text("inventory_effects.InventoryEffectPresenter.effect.text_01"),
            "update": copy_text("inventory_effects.InventoryEffectPresenter.effect.text_02"),
            "remove": copy_text("inventory_effects.InventoryEffectPresenter.effect.text_03"),
        }.get(action, copy_text("inventory_effects.InventoryEffectPresenter.effect.text_02"))
        lines = [
            copy_text("inventory_effects.InventoryEffectPresenter.effect.text_05", value=self.characters[character_id]),
            f"{verb}: {name}" + (f" ×{_value(quantity)}" if quantity is not None else ""),
        ]
        changes = dict(effect.get("changes") or {})
        replacement = changes.get("item_template_id")
        if replacement is not None:
            lines.append(
                copy_text("inventory_effects.InventoryEffectPresenter.effect.text_06")
                + item_display_name(await self._catalog("item", replacement))
            )
        lines.extend(await self._fields(character_id, changes))
        existing = {row["item_modification_id"]: row["name"] for row in item.get("modifications", ())}
        for edit in changes.get("modifications", ()):
            previous = existing.get(edit.get("id"), "Модификация")
            if edit.get("remove"):
                lines.append(f"Снять модификацию «{previous}»")
            else:
                verb = "Изменить" if "id" in edit else "Добавить"
                lines.append(f"{verb} модификацию «{edit.get('name', previous)}»")
        return "\n".join(lines)

    async def snapshot(self, value, effect):
        """Render materialized inventory rows for the before or after side of a decision."""
        if value is None:
            return copy_text("inventory_effects.compact_effect_blocks.text_02")
        rows = [value] if isinstance(value, Mapping) else list(value)
        rows = [{**row, "retired_at": bool(row.get("retired_at"))} for row in rows if isinstance(row, Mapping)]
        lines = []
        for row in group_inventory(rows):
            name = await self._name(effect["character_id"], row)
            lines.append(
                f"{name} ×{_value(row.get('quantity'))}"
                + (
                    copy_text("inventory_effects.InventoryEffectPresenter.snapshot.text_02")
                    if row.get("retired_at")
                    else ""
                )
            )
            fields = {key: part for key, part in row.items() if key != "quantity"}
            lines.extend(await self._fields(effect["character_id"], fields))
            if effect.get("changes", {}).get("modifications"):
                lines.extend(f"{mod['name']} — {mod['description']}" for mod in row.get("modifications", ()))
            lines.extend(line.strip() for line in inventory_technique_contents(row))
        return "\n".join(lines) or copy_text("inventory_effects.compact_effect_blocks.text_02")

    async def comparison(self, change):
        """List only inventory facts modified by the projected operation."""
        effect, before, after = change["effect"], change["before"], change["after"]
        character_id = effect["character_id"]
        current = before or (next(iter(after), None) if isinstance(after, list) else after) or {}
        title = item_display_name(current) if current.get("name") else await self._name(character_id, current)
        if effect["action"] != "update":
            remaining = after if isinstance(after, Mapping) and not after.get("retired_at") else {}
            added = isinstance(after, list) and effect["action"] == "add"
            quantity = sum(Decimal(str(row["quantity"])) for row in after) if added else remaining.get("quantity", 0)
            rows = _changed_values(
                {"Количество": _value((before or {}).get("quantity", 0))}, {"Количество": _value(quantity)}
            )
            if added or (effect["action"] == "add" and not before):
                placed = self._placement(character_id, current)
                if current.get("location") is not None or current.get("parent_item_id") is not None:
                    rows.append({"label": "Размещение", "before": "—", "after": placed})
            return self._review_group(character_id, title, rows)

        old_fields = await self._review_values(character_id, before)
        new_fields = await self._review_values(character_id, after)
        rows = _changed_values(old_fields, new_fields)
        rows.extend(_modification_comparison(before, after, effect.get("changes", {}).get("modifications", ())))
        return self._review_group(character_id, title, rows)

    async def _review_values(self, character_id, row):
        """Pin the review to named facts from the projected or accepted snapshot."""
        fields = {"Предмет": item_display_name(row) if row.get("name") else await self._name(character_id, row)}
        fields["Размещение"] = self._placement(character_id, row)
        fields.update({label: _value(row[field], field) for field, label in _FIELDS.items() if field in row})
        if filling := row.get("sealed_technique"):
            technique = filling.get("technique")
            fields["Запечатанная техника"] = technique_reference_name(technique) if technique else "—"
            if operation := filling.get("sealing_technique"):
                fields["Техника запечатывания"] = technique_reference_name(operation)
            for prefix, label in _FILLING_LABELS.items():
                fields[label] = _named_ninjutsu(filling.get(f"{prefix}_name"), filling.get(f"{prefix}_ninjutsu"))
        elif sealing := row.get("sealing_technique_id"):
            fields["Техника запечатывания"] = technique_reference_name(await self._catalog("combat", sealing))
        return fields

    def _review_group(self, character_id, title, rows):
        """Associate comparison rows with their resolved character name and action title."""
        return {"character": self.characters[character_id], "title": title, "rows": rows}


def _named_ninjutsu(name, technique_stat):
    """Keep the saved Ninjutsu beside the named character when known."""
    return f"{name or 'Не указан'} (Ниндзюцу {_value(technique_stat)})" if technique_stat is not None else name or "—"


def _changed_values(before, after):
    """Compare display fields in source order and represent missing values with a dash."""
    return [
        {"label": label, "before": before.get(label, "—"), "after": after.get(label, "—")}
        for label in dict.fromkeys((*before, *after))
        if before.get(label, "—") != after.get(label, "—")
    ]


def _modification_comparison(before, after, edits):
    """Compare only the changed names, descriptions and property fields on owned modifications."""
    old = {mod.get("item_modification_id"): mod for mod in before.get("modifications", ())}
    new = {mod.get("item_modification_id"): mod for mod in after.get("modifications", ())}
    additions = iter(mod for mod in after.get("modifications", ()) if not mod.get("item_modification_id"))
    rows = []
    for edit in edits:
        mod_id = edit.get("id")
        previous = old.get(mod_id, {}) if mod_id is not None else {}
        updated = new.get(mod_id, {}) if mod_id is not None else next(additions, edit)
        title = previous.get("name") or updated.get("name") or "Модификация"
        if not previous or not updated:
            rows.append(
                {
                    "label": title,
                    "before": "Установлена" if previous else "—",
                    "after": "Снята" if previous else "Добавлена",
                }
            )
        values = (
            {"Название": "name", "Описание": "description"} if previous and updated else {"Описание": "description"}
        )
        rows.extend(
            _changed_values(
                {f"{title} · {label}": previous[key] for label, key in values.items() if previous.get(key) and updated},
                {f"{title} · {label}": updated[key] for label, key in values.items() if updated.get(key)},
            )
        )
        if updated:
            label = f"{title} · Владелец техники"
            rows.extend(
                _changed_values(
                    {
                        label: _named_ninjutsu(
                            previous.get("technique_owner_name"), previous.get("technique_owner_ninjutsu")
                        )
                    },
                    {
                        label: _named_ninjutsu(
                            updated.get("technique_owner_name"), updated.get("technique_owner_ninjutsu")
                        )
                    },
                )
            )
    return rows
