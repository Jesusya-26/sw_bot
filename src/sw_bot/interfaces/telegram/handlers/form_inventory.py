"""Persistent catalog-backed equipment forms and exact instance selection."""

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.interfaces.telegram.controls import send
from sw_bot.interfaces.telegram.inventory_display import grouped_inventory_leaves
from sw_bot.interfaces.telegram.style import card
from sw_bot.messages import text as copy_text

from .change_input import effect_menu
from .form_common import choose_state, review_input_controls, state_set

PAGE_SIZE = 8
LOCATIONS = {
    "carried": copy_text("dossier_view._inventory.text_01"),
    "equipped": copy_text("dossier_view._inventory.text_02"),
    "storage": copy_text("dossier_view._inventory.text_03"),
}
CONDITIONS = {
    "new": copy_text("presentation.text_23"),
    "good": copy_text("presentation.text_24"),
    "worn": copy_text("presentation.text_25"),
    "damaged": copy_text("presentation.text_26"),
    "broken": copy_text("presentation.text_27"),
}
FIELDS = {
    "quantity": copy_text("inventory_effects.text_01"),
    "placement": copy_text("review_editor._group.text_09"),
    "item_template_id": copy_text("form_inventory.text_11"),
    "condition": copy_text("inventory_effects.text_03"),
    "durability": copy_text("inventory_effects.text_04"),
    "sealing_technique_id": copy_text("form_inventory.text_14"),
    "compartment": copy_text("form_inventory.text_15"),
}


async def inventory_question(message, services, telegram_id, payload, previous=None):
    """Start an equipment request without accepting private item definitions."""
    await InventoryForm(message, services, telegram_id, payload, previous).open()


async def choose_inventory(message, services, telegram_id, state, value):
    """Continue only a choice issued by the current persisted form revision."""
    form = InventoryForm(message, services, telegram_id, state.payload, state)
    handlers = {
        "action": form.action,
        "catalog": form.catalog_value,
        "owned": form.owned_value,
        "field": form.field_value,
        "condition": form.condition_value,
        "placement": form.placement_value,
        "parent": form.parent_value,
    }
    await handlers[form.data["inventory_stage"]](value)


async def message_inventory(message, services, telegram_id, state, text):
    """Parse a quantity, condition value, or a catalog search query."""
    await InventoryForm(message, services, telegram_id, state.payload, state).text_value(text)


class InventoryForm:
    """Bind one dialog transition to an actor and a versioned conversation.

    Choices keep concrete instance IDs even when the display groups identical
    leaves. Completed transitions produce ordinary reviewed dossier effects.
    """

    # The adapter binds transport, actor and persisted state once per transition.
    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def __init__(self, message, services, telegram_id, payload, previous):
        """Bind an inventory editing dialog to the current Telegram actor and message."""
        self.message = message
        self.services = services
        self.telegram_id = telegram_id
        self.data = deepcopy(payload)
        self.previous = previous

    async def choose(self, stage, text, values):
        """Persist the next inventory choice and display its permitted answers."""
        await choose_state(
            self.message,
            self.services,
            self.telegram_id,
            "inventory_choice",
            {**self.data, "inventory_stage": stage},
            text,
            values,
            self.previous,
            title=copy_text("catalog_admin_ui.text_03"),
        )

    async def prompt(self, field, text):
        """Ask for a typed value while retaining the current inventory operation."""
        state = await state_set(
            self.services, self.telegram_id, "inventory_text", {**self.data, "inventory_field": field}, self.previous
        )
        await send(
            self.message,
            card(FIELDS.get(field, copy_text("form_catalog_admin.show_entries.text_03")), text),
            review_input_controls(state),
        )

    async def open(self):
        """Show the inventory operations available from the current request."""
        await self.choose(
            "action",
            copy_text("form_inventory.InventoryForm.open.text_01"),
            [
                (copy_text("inventory_effects.InventoryEffectPresenter.effect.text_01"), "add"),
                (copy_text("form_inventory.InventoryForm.open.text_03"), "move"),
                (copy_text("inventory_effects.InventoryEffectPresenter.effect.text_02"), "update"),
                (copy_text("inventory_effects.InventoryEffectPresenter.effect.text_03"), "remove"),
            ],
        )

    async def action(self, value):
        """Dispatch the selected operation to the relevant inventory or catalog screen."""
        self.data["inventory_transfer"] = value == "move"
        self.data["effect"]["action"] = "update" if value == "move" else value
        if value == "add":
            self.data["inventory_field"] = "item_template_id"
            await self.catalog(query="")
        else:
            await self.owned()

    async def catalog(self, *, offset=0, query=None):
        """List eligible item definitions for the current inventory action."""
        field = self.data.get("inventory_field", "item_template_id")
        kind = "combat" if field == "sealing_technique_id" else "item"
        query = self.data.get("inventory_query", "") if query is None else query
        entries = await self.services.catalogs.search_entries(
            telegram_id=self.telegram_id, kind=kind, query=query, limit=PAGE_SIZE + 1, offset=offset
        )
        key = "combat_technique_id" if kind == "combat" else "item_template_id"
        values = [
            (row["name"] + (f" [{row['rank']}]" if kind == "combat" and row.get("rank") else ""), {"entry": row[key]})
            for row in entries[:PAGE_SIZE]
        ]
        values += page_choices(offset, len(entries) > PAGE_SIZE)
        values.append((copy_text("form_catalog_admin.show_entries.text_03"), "search"))
        self.data.update(inventory_query=query, inventory_catalog_kind=kind)
        await self.choose(
            "catalog",
            (
                copy_text("form_inventory.InventoryForm.catalog.text_02")
                if kind == "item"
                else copy_text("form_inventory.InventoryForm.catalog.text_03")
            ),
            values,
        )

    async def catalog_value(self, value):
        """Advance after the user selects the shared item definition."""
        if value == "search":
            await self.prompt("search", copy_text("forms.form_choice.text_03"))
        elif "page" in value:
            await self.catalog(offset=value["page"])
        elif self.data["effect"]["action"] == "add":
            self.data["effect"]["item_template_id"] = value["entry"]
            await self.prompt("quantity", copy_text("form_inventory.InventoryForm.catalog_value.text_02"))
        else:
            await self.finish_patch({self.data["inventory_field"]: value["entry"]})

    async def _inventory(self):
        """Load the character inventory authorized for the current actor."""
        return await self.services.inventory_changes.get_inventory(
            telegram_id=self.telegram_id, character_id=self.data["character_id"]
        )

    async def owned(self, *, offset=0):
        """List owned inventory entries applicable to the selected operation."""
        view = await self._inventory()
        items = view["items"]
        if self.data.get("inventory_transfer"):
            items = [item for item in items if item["placement_kind"] == "stored"]
        groups = grouped_inventory_leaves(items)
        values = [
            (
                f"{storage_name(row, view['items'])} ×{number(row['quantity'])}"
                f" · {placement_label(row, view['items'])}",
                {"instances": row["_instance_ids"]},
            )
            for row in groups[offset : offset + PAGE_SIZE]
        ]
        values += page_choices(offset, offset + PAGE_SIZE < len(groups))
        self.data["inventory_token"] = view["state_token"]
        await self.choose(
            "owned",
            (
                copy_text("form_inventory.InventoryForm.owned.text_01")
                if groups
                else copy_text("form_inventory.InventoryForm.owned.text_02")
            ),
            values,
        )

    async def selected(self):
        """Resolve the persisted selection against the current inventory."""
        view = await self._inventory()
        if view["state_token"] != self.data["inventory_token"]:
            raise ConflictError(copy_text("form_inventory.InventoryForm.selected.text_01"))
        by_id = {row["inventory_item_id"]: row for row in view["items"]}
        ids = self.data["inventory_instances"]
        if any(item_id not in by_id for item_id in ids):
            raise ConflictError(copy_text("form_inventory.InventoryForm.selected.text_02"))
        return [by_id[item_id] for item_id in ids]

    async def owned_value(self, value):
        """Choose the next step for a selected concrete inventory item."""
        if "page" in value:
            await self.owned(offset=value["page"])
            return
        self.data["inventory_instances"] = value["instances"]
        items = await self.selected()
        if self.data["effect"]["action"] == "remove":
            total = sum(Decimal(str(row["quantity"])) for row in items)
            await self.prompt(
                "quantity", copy_text("form_inventory.InventoryForm.owned_value.text_01", value=number(total))
            )
        elif self.data.get("inventory_transfer"):
            await self.placement()
        else:
            await self.edit_fields(items)

    async def edit_fields(self, items):
        """Keep the selected inventory entry available for additional field edits."""
        fields = ["quantity", "placement", "item_template_id", "condition", "durability"]
        if len(items) == 1 and items[0].get("sealed_technique"):
            fields.append("sealing_technique_id")
        values = [(FIELDS[field], field) for field in fields]
        if self.data.get("_inventory_context") and self.data.get("effects"):
            values.append((copy_text("changes.inventory.done"), "summary"))
        await self.choose(
            "field",
            items[0]["name"] + copy_text("form_inventory.InventoryForm.owned_value.text_02"),
            values,
        )

    async def field_value(self, value):
        """Apply a field selection to the pending inventory edit."""
        self.data["inventory_field"] = value
        if value == "summary":
            await self.return_to_request(self.data["effects"])
        elif value in {"item_template_id", "sealing_technique_id"}:
            await self.catalog(query=copy_text("display_values.text_12") if value == "sealing_technique_id" else "")
        elif value == "placement":
            await self.placement()
        elif value == "condition":
            await self.choose(
                "condition",
                copy_text("form_inventory.InventoryForm.field_value.text_02"),
                [(label, key) for key, label in CONDITIONS.items()],
            )
        else:
            await self.prompt(
                value,
                (
                    copy_text("form_inventory.InventoryForm.field_value.text_03")
                    if value == "quantity"
                    else copy_text("form_inventory.InventoryForm.field_value.text_04")
                ),
            )

    async def condition_value(self, value):
        """Store the selected condition value for the item edit."""
        await self.finish_patch({"condition": value})

    async def placement(self):
        """List the permitted placement choices for the selected item."""
        locations = [(label, {"location": key}) for key, label in LOCATIONS.items()]
        if self.data.get("_inventory_context"):
            locations += await self.parent_choices(offset=0)
        else:
            locations.append((copy_text("form_inventory.InventoryForm.placement.text_03"), "parent"))
        await self.choose(
            "placement",
            (
                copy_text("form_inventory.InventoryForm.placement.text_01")
                if self.data.get("inventory_transfer")
                else copy_text("form_inventory.InventoryForm.placement.text_02")
            ),
            locations,
        )

    async def placement_value(self, value):
        """Use the selected placement to complete the edit or choose a parent."""
        if value == "parent":
            await self.parents()
        elif "parent" in value:
            await self.parent_value(value)
        elif "page" in value:
            await self.parents(offset=value["page"])
        else:
            await self.finish_placement(location=value["location"])

    async def parent_choices(self, *, offset):
        """List valid parent candidates without the item or its descendants."""
        view = await self._inventory()
        excluded = set(self.data.get("inventory_instances", []))
        while True:
            children = {row["inventory_item_id"] for row in view["items"] if row.get("parent_item_id") in excluded}
            if children <= excluded:
                break
            excluded |= children
        rows = [
            row
            for row in view["items"]
            if row["inventory_item_id"] not in excluded
            and row.get("is_container")
            and (row.get("container_profile") or {}).get("storage_kind") != "sealing"
        ]
        values = [
            (storage_name(row, view["items"]), {"parent": row["inventory_item_id"]})
            for row in rows[offset : offset + PAGE_SIZE]
        ]
        values += page_choices(offset, offset + PAGE_SIZE < len(rows))
        return values

    async def parents(self, *, offset=0):
        """Display a page of eligible containers and a way back to root locations."""
        values = await self.parent_choices(offset=offset)
        has_choices = bool(values)
        values.append((copy_text("form_inventory.InventoryForm.parents.text_01"), "placement"))
        await self.choose(
            "parent",
            (
                copy_text("form_inventory.InventoryForm.parents.text_02")
                if has_choices
                else copy_text("form_inventory.InventoryForm.parents.text_03")
            ),
            values,
        )

    async def parent_value(self, value):
        """Continue the placement edit with the selected parent container."""
        if value == "placement":
            await self.placement()
        elif "page" in value:
            await self.parents(offset=value["page"])
        else:
            view = await self._inventory()
            parent = next((row for row in view["items"] if row["inventory_item_id"] == value["parent"]), None)
            if parent is None:
                raise ConflictError(copy_text("form_inventory.InventoryForm.parent_value.text_01"))
            count = (parent.get("container_profile") or {}).get("compartment_count", 1)
            if count > 1:
                self.data.update(inventory_parent=value["parent"], inventory_compartments=count)
                await self.prompt(
                    "compartment", copy_text("form_inventory.InventoryForm.parent_value.text_02", count=count)
                )
            else:
                await self.finish_placement(parent=value["parent"])

    async def text_value(self, text):
        """Validate a typed inventory field and advance the current action."""
        field = self.data["inventory_field"]
        if field == "compartment":
            value = decimal(text)
            if value != value.to_integral_value() or not 1 <= value <= self.data["inventory_compartments"]:
                raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.text_value.text_01"))
            await self.finish_placement(parent=self.data["inventory_parent"], compartment=int(value))
            return
        if field == "search":
            self.data["inventory_field"] = (
                "sealing_technique_id" if self.data.get("inventory_catalog_kind") == "combat" else "item_template_id"
            )
            await self.catalog(query=text.strip())
            return
        value = None if field == "durability" and text.strip() == "—" else decimal(text)
        if field == "durability":
            if value is not None and not 0 <= value <= 100:
                raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.text_value.text_02"))
            await self.finish_patch({field: None if value is None else number(value)})
            return
        if value <= 0:
            raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.text_value.text_03"))
        action = self.data["effect"]["action"]
        if action == "add":
            self.data["effect"]["quantity"] = number(value)
            await self.placement()
        elif action == "remove":
            await self.writeoff(value)
        else:
            if len(await self.selected()) != 1:
                raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.text_value.text_04"))
            await self.finish_patch({"quantity": number(value)})

    async def finish_placement(self, *, parent=None, location=None, compartment=None):
        """Build and preview the completed inventory placement change."""
        patch = {
            "parent_item_id": parent,
            "location": location,
            "placement_kind": "stored",
            "compartment_index": compartment,
            "equipment_slot": None,
        }
        if self.data["effect"]["action"] == "add":
            await self.finish([{**self.data["effect"], "changes": patch}])
        else:
            await self.finish_patch(patch)

    async def finish_patch(self, patch):
        """Build the update effect from the selected item and edited values."""
        items = await self.selected()
        await self.finish(
            [
                {
                    **self.data["effect"],
                    "inventory_item_id": item["inventory_item_id"],
                    "expected_state": self.data["inventory_token"],
                    "changes": patch,
                }
                for item in items
            ]
        )

    async def writeoff(self, quantity):
        """Prepare the effect that removes the selected inventory quantity."""
        items = await self.selected()
        if quantity > sum(Decimal(str(item["quantity"])) for item in items):
            raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.writeoff.text_01"))
        effects = []
        for item in items:
            take = min(quantity, Decimal(str(item["quantity"])))
            if take > 0:
                effects.append(
                    {
                        **self.data["effect"],
                        "inventory_item_id": item["inventory_item_id"],
                        "quantity": number(take),
                        "expected_state": self.data["inventory_token"],
                        "changes": {},
                    }
                )
                quantity -= take
        await self.finish(effects)

    async def finish(self, additions):
        """Return the completed inventory effect to its owning request form."""
        effects = deepcopy(self.data.get("effects", []))
        for addition in additions:
            existing = next(
                (
                    effect
                    for effect in effects
                    if effect["kind"] == "inventory"
                    and effect.get("inventory_item_id") == addition.get("inventory_item_id")
                    and addition.get("inventory_item_id") is not None
                ),
                None,
            )
            if existing:
                if existing["action"] != "update" or addition["action"] != "update":
                    raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.finish.text_01"))
                if existing["expected_state"] != addition["expected_state"]:
                    raise ConflictError(copy_text("form_inventory.InventoryForm.finish.text_02"))
                existing["changes"].update(addition["changes"])
            else:
                effects.append(addition)
        if len(effects) > 100:
            raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.finish.text_03"))
        if self.data.get("mode") in {"proposal", "post"}:
            await self.services.dossier_changes.preview_changes(
                telegram_id=self.telegram_id, character_id=self.data["character_id"], effects=effects
            )
        else:
            await self.services.workflow.validate_effects(telegram_id=self.telegram_id, effects=effects)
        if (
            self.data.get("_inventory_context")
            and self.data["effect"]["action"] == "update"
            and not self.data.get("inventory_transfer")
        ):
            self.data["effects"] = effects
            await self.edit_fields(await self.selected())
            return
        await self.return_to_request(effects)

    async def return_to_request(self, effects):
        """Leave inventory selection while keeping the accepted changes on the dossier draft."""
        payload = {
            key: value
            for key, value in self.data.items()
            if not key.startswith("inventory_") and key not in {"effect", "choices", "field", "_inventory_context"}
        }
        await effect_menu(self.message, self.services, self.telegram_id, {**payload, "effects": effects}, self.previous)


def storage_name(item, items):
    """Distinguish identical containers with stable inventory-order numbers."""
    peers = [row for row in items if row.get("is_container") and row["name"] == item["name"]]
    if len(peers) < 2:
        return item["name"]
    index = next(index for index, row in enumerate(peers, 1) if row["inventory_item_id"] == item["inventory_item_id"])
    return f"{item['name']} · {index}"


def placement_label(item, items):
    """Show the actual source container instead of an ambiguous generic location."""
    parent = next((row for row in items if row["inventory_item_id"] == item.get("parent_item_id")), None)
    if parent is not None:
        kind = {
            "mounted": copy_text("inventory_effects.InventoryEffectPresenter._placement.text_02"),
            "sealed": copy_text("inventory_effects.InventoryEffectPresenter._placement.text_03"),
        }.get(item.get("placement_kind"), copy_text("inventory_effects.InventoryEffectPresenter._placement.text_04"))
        compartment = (
            copy_text("form_inventory.placement_label.text_04", compartment_index=item["compartment_index"])
            if item.get("compartment_index")
            else ""
        )
        return f"{kind} «{storage_name(parent, items)}»{compartment}"
    return LOCATIONS.get(item.get("location"), copy_text("form_inventory.placement_label.text_05"))


def page_choices(offset, has_next):
    """Use bounded catalog and instance pages without truncating the search space."""
    values = (
        [(copy_text("form_inventory.page_choices.text_01"), {"page": max(0, offset - PAGE_SIZE)})] if offset else []
    )
    return values + (
        [(copy_text("form_inventory.page_choices.text_02"), {"page": offset + PAGE_SIZE})] if has_next else []
    )


def decimal(text):
    """Parse a finite decimal from an inventory input value."""
    try:
        value = Decimal(text.strip().replace(",", "."))
        if not value.is_finite() or value.copy_abs() >= Decimal("1e9") or value.as_tuple().exponent < -3:
            raise InvalidOperation
        return value
    except InvalidOperation as exc:
        raise ApplicationValidationError(copy_text("form_inventory.decimal.text_01")) from exc


def number(value):
    """Parse a numeric callback value used by the inventory editor."""
    return format(Decimal(str(value)).normalize(), "f")
