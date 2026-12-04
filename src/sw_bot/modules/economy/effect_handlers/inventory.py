"""Reviewed additions, instance edits, and auditable quantity write-offs."""

from copy import deepcopy
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as m
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.catalogs.technique_access import visibility as technique_visibility
from sw_bot.modules.economy.effect_handlers.contracts import EffectHandler, InventoryEffect
from sw_bot.modules.inventory.authorship import snapshot_authorship
from sw_bot.modules.inventory.changes_contract import ATTRIBUTION_FIELDS, PLACEMENT_FIELDS, normalize_inventory
from sw_bot.modules.inventory.changes_state import json_value, projected_state, read_template, rows, with_template
from sw_bot.modules.inventory.modification_changes import apply_modifications, project_modifications
from sw_bot.modules.workflow.storage import add, one, utcnow

MAX_CONCRETE_ITEMS = 10_000
RANKS = ("E", "D", "C", "B", "A", "S")
FILLING_FIELDS = frozenset({"technique_id", "sealing_technique_id", *ATTRIBUTION_FIELDS})
INSTANCE_FIELDS = frozenset(
    {
        "item_template_id",
        "quantity",
        "parent_item_id",
        "placement_kind",
        "compartment_index",
        "location",
        "equipment_slot",
        "condition",
        "durability",
        "is_deployed",
        "retired_at",
    }
)


class InventoryHandler(EffectHandler[InventoryEffect]):
    """Project ordered inventory edits and persist approved items with immutable evidence."""

    fields = frozenset({"action", "inventory_item_id", "item_template_id", "quantity", "changes", "expected_state"})
    model = m.RequestInventoryEffect

    def normalize(self, effect):
        """Validate the command's item, quantity, placement and revision fields."""
        return normalize_inventory(effect)

    async def project(self, context, effect):
        """Dispatch one effect to the shared projected state for the target character."""
        character = await one(context.connection, m.Character, m.Character.character_id == effect["character_id"])
        if not character or character["status"] != "active":
            raise ConflictError(copy_text("characters.batch_changes.BatchChangeService.compile.text_02"))
        state = await projected_state(context, effect["character_id"])
        state["owner_user_id"] = character["user_id"]
        if effect.get("expected_state") is not None and effect["expected_state"] != state["state_token"]:
            raise ConflictError(copy_text("economy.effect_handlers.inventory.InventoryHandler.project.text_02"))
        if effect["action"] == "add":
            return None, await self._add_projection(context, state, effect)
        item = state["items"].get(effect["inventory_item_id"])
        if item is None or item.get("retired_at") is not None:
            raise ConflictError(copy_text("economy.effect_handlers.inventory.InventoryHandler.project.text_03"))
        before = deepcopy(item)
        after = deepcopy(item)
        if effect["action"] == "remove":
            self._remove_projection(after, effect)
        else:
            after = await self._update_projection(context, state, after, effect)
        state["items"][item["inventory_item_id"]] = after
        return before, deepcopy(after)

    @staticmethod
    def _remove_projection(item, effect):
        """Reduce quantity or retire an item when the full remaining quantity is removed."""
        removed = Decimal(effect.get("quantity") or item["quantity"])
        if removed > Decimal(item["quantity"]):
            raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.writeoff.text_01"))
        if item["placement_kind"] in {"mounted", "sealed"}:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._remove_projection.text_02")
            )
        if removed == Decimal(item["quantity"]):
            item["retired_at"] = utcnow()
        else:
            item["quantity"] = Decimal(item["quantity"]) - removed

    async def _update_projection(self, context, state, item, effect):
        """Apply changes to a projected item, preserving placement and filling rules."""
        patch = dict(effect["changes"])
        patch.update(
            {field: effect[field] for field in ("quantity", "item_template_id") if effect.get(field) is not None}
        )
        desired_kind = patch.get("placement_kind", item["placement_kind"])
        if item["placement_kind"] in {"mounted", "sealed"} or desired_kind in {"mounted", "sealed"}:
            if any(patch.get(field, item.get(field)) != item.get(field) for field in PLACEMENT_FIELDS):
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.inventory.InventoryHandler._update_projection.text_01")
                )
        if "item_template_id" in patch and patch["item_template_id"] != item["item_template_id"]:
            if item["placement_kind"] in {"mounted", "sealed"} or any(
                item.get(field)
                for field in (
                    "modifications",
                    "sealing_profile",
                    "mount_host",
                    "sealed_technique",
                    "installation",
                    "puppet_assembly",
                    "remains",
                )
            ):
                raise ApplicationValidationError(
                    copy_text("economy.effect_handlers.inventory.InventoryHandler._update_projection.text_02")
                )
            item = with_template(item, await self._template(context, state, patch["item_template_id"]))
        technique_id = patch.pop("technique_id", None)
        if technique_id is not None:
            await self._correct_payload(context, item, technique_id)
        operation_id = patch.pop("sealing_technique_id", None)
        if operation_id is not None:
            await self._correct_operation(context, item, operation_id)
        attribution = {key: patch.pop(key) for key in ATTRIBUTION_FIELDS if key in patch}
        if attribution:
            await self._correct_attribution(context, item, attribution)
        if modifications := patch.pop("modifications", None):
            await project_modifications(context.connection, item, modifications)
        item.update(patch)
        for field in ("quantity", "durability"):
            if patch.get(field) is not None:
                item[field] = Decimal(patch[field])
        return item

    @staticmethod
    async def _correct_attribution(context, item, patch):
        """Resolve real character links and freeze explicitly reviewed historical stats."""
        filling = item.get("sealed_technique")
        if not filling:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_attribution.text_01")
            )
        for prefix in ("technique_owner", "sealed_by"):
            id_key, stat_key = f"{prefix}_character_id", f"{prefix}_ninjutsu"
            if id_key not in patch and stat_key not in patch:
                continue
            character_id = patch.get(id_key, filling.get(id_key))
            name = None
            if character_id is not None:
                character = await one(context.connection, m.Character, m.Character.character_id == character_id)
                if character is None:
                    raise ApplicationValidationError(
                        copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_attribution.text_02")
                    )
                name = character["name"]
            _, ninjutsu = await snapshot_authorship(
                context.connection, character_id=character_id, ninjutsu=patch.get(stat_key, filling.get(stat_key))
            )
            filling.update({id_key: character_id, stat_key: ninjutsu, f"{prefix}_name": name})

    @staticmethod
    async def _template(context, state, template_id):
        """Resolve a visible definition into the current transaction's inventory snapshot."""
        template = state["templates"].get(template_id)
        if template is None:
            template = await read_template(context.connection, template_id)
        if template is None or not template["is_active"]:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._template.text_01")
            )
        if template.get("catalog_kind") == "unique" and template.get("owner_user_id") != state["owner_user_id"]:
            raise ApplicationValidationError(copy_text("item_proposal.private_denied"))
        state["templates"][template_id] = template
        return template

    async def _add_projection(self, context, state, effect):
        """Create projected item rows using the requested definition and its stacking rules."""
        template = await self._template(context, state, effect["item_template_id"])
        quantity = Decimal(effect["quantity"])
        state["created_count"] = state.get("created_count", 0) + 1
        if state["created_count"] > MAX_CONCRETE_ITEMS:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._add_projection.text_02")
            )
        item = {
            "inventory_item_id": state["next_id"],
            "character_id": effect["character_id"],
            "item_template_id": effect["item_template_id"],
            "parent_item_id": None,
            "location": "carried",
            "placement_kind": "stored",
            "compartment_index": None,
            "equipment_slot": None,
            "is_deployed": False,
            "condition": None,
            "durability": None,
            "quantity": quantity,
            "retired_at": None,
            "modifications": [],
            "sealing_profile": None,
            "mount_host": None,
            "sealed_technique": None,
        }
        item.update(effect["changes"])
        if item["parent_item_id"] is not None and "location" not in effect["changes"]:
            item["location"] = None
        item = with_template(item, template)
        if item["placement_kind"] in {"sealed", "mounted"}:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._add_projection.text_03")
            )
        state["items"][item["inventory_item_id"]] = item
        state["next_id"] -= 1
        return deepcopy(item)

    @staticmethod
    async def _correct_payload(context, item, technique_id):
        """Resolve a changed payload independently of the technique used to seal it."""
        filling = item.get("sealed_technique")
        if not filling:
            raise ApplicationValidationError("На предмете пока нет запечатанной техники.")
        model = m.CombatTechnique
        technique = await one(
            context.connection,
            model,
            model.combat_technique_id == technique_id,
            await technique_visibility(context.connection, context.actor, kind="combat"),
        )
        if not technique or technique["rank"] not in RANKS:
            raise ApplicationValidationError("Выбери доступную боевую технику с указанным рангом.")
        filling["technique_id"] = technique_id
        filling["technique"] = {
            key: technique[key] for key in ("name", "rank", "technique_type", "technique_subtype", "description")
        }

    @staticmethod
    async def _correct_operation(context, item, operation_id):
        """Correct the technique used to prepare a filling while preserving creator evidence."""
        filling = item.get("sealed_technique")
        if not filling or filling.get("sealed_technique_id") is None:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_operation.text_01")
            )
        if operation_id == filling.get("technique_id"):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_operation.text_02")
            )
        operations = await rows(
            context.connection,
            m.CombatTechnique,
            m.CombatTechnique.combat_technique_id == operation_id,
            catalog_entry_available("combat", m.CombatTechnique.combat_technique_id),
        )
        operation = operations[0] if operations else None
        payload_rank = filling["technique"].get("rank")
        if not operation or operation["rank"] not in RANKS or payload_rank not in RANKS:
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_operation.text_03")
            )
        if RANKS.index(operation["rank"]) < RANKS.index(payload_rank):
            raise ApplicationValidationError(
                copy_text("economy.effect_handlers.inventory.InventoryHandler._correct_operation.text_04")
            )
        filling["sealing_technique_id"] = operation_id
        filling["sealing_technique"] = {"name": operation["name"], "rank": operation["rank"]}

    async def persist(self, context, request_id, change):
        """Record immutable snapshots before mutating any accepted instance."""
        effect = change["effect"]
        if effect["action"] == "add":
            after = change["after"] if isinstance(change["after"], list) else [change["after"]]
            for item in after:
                item["inventory_item_id"] = await self._reserve_id(context)
        elif effect["action"] == "update" and change["after"].get("sealed_technique"):
            before_filling = change["before"]["sealed_technique"]
            after_filling = change["after"]["sealed_technique"]
            current_id = context.projected.get("persisted_filling_ids", {}).get(effect["inventory_item_id"])
            if current_id is not None:
                before_filling["sealed_technique_id"] = current_id
                after_filling["sealed_technique_id"] = current_id
            if any(before_filling.get(field) != after_filling.get(field) for field in FILLING_FIELDS):
                after_filling["sealed_technique_id"] = await self._reserve_filling_id(context)
        values = {key: value for key, value in effect.items() if key != "kind"}
        effect_id = await add(
            context.connection,
            self.model,
            request_id=request_id,
            before_state=json_value(change["before"]),
            after_state=json_value(change["after"]),
            **values,
        )
        await self.apply(context, request_id, change, effect_id)
        if effect["action"] == "update" and change["after"].get("sealed_technique"):
            context.projected.setdefault("persisted_filling_ids", {})[effect["inventory_item_id"]] = change["after"][
                "sealed_technique"
            ]["sealed_technique_id"]

    @staticmethod
    async def _reserve_filling_id(context):
        """Allocate the identifier used by both the new filling and its audit snapshot."""
        if context.connection.dialect.name == "postgresql":
            return (
                await context.connection.execute(
                    sa.text(
                        "SELECT nextval(pg_get_serial_sequence('inventory.sealed_techniques','sealed_technique_id'))"
                    )
                )
            ).scalar_one()
        key = "filling_next_persisted_id"
        if key not in context.projected:
            context.projected[key] = (
                await context.connection.execute(sa.select(sa.func.max(m.SealedTechnique.sealed_technique_id)))
            ).scalar_one() or 0
        context.projected[key] += 1
        return context.projected[key]

    @staticmethod
    async def _reserve_id(context):
        """Allocate the identifier used by both the new item and its audit snapshot."""
        if context.connection.dialect.name == "postgresql":
            return (
                await context.connection.execute(
                    sa.text("SELECT nextval(pg_get_serial_sequence('inventory.inventory_items','inventory_item_id'))")
                )
            ).scalar_one()
        key = "inventory_next_persisted_id"
        if key not in context.projected:
            context.projected[key] = (
                await context.connection.execute(sa.select(sa.func.max(m.InventoryItem.inventory_item_id)))
            ).scalar_one() or 0
        context.projected[key] += 1
        return context.projected[key]

    async def apply(self, context, request_id, change, effect_id):
        """Persist the approved item projection and version any modified filling."""
        effect, after = change["effect"], change["after"]
        if effect["action"] == "add":
            for item in after if isinstance(after, list) else [after]:
                await add(
                    context.connection,
                    m.InventoryItem,
                    inventory_item_id=item["inventory_item_id"],
                    character_id=effect["character_id"],
                    source_request_id=request_id,
                    **{field: item[field] for field in INSTANCE_FIELDS},
                )
            return
        modifications = effect["changes"].get("modifications", ())
        if removed := [edit for edit in modifications if edit.get("remove")]:
            await apply_modifications(context.connection, effect["inventory_item_id"], request_id, removed)
        await context.connection.execute(
            sa.update(m.InventoryItem)
            .where(
                m.InventoryItem.inventory_item_id == effect["inventory_item_id"],
                m.InventoryItem.character_id == effect["character_id"],
                m.InventoryItem.retired_at.is_(None),
            )
            .values(**{field: after[field] for field in INSTANCE_FIELDS}, updated_at=utcnow())
        )
        if remaining := [edit for edit in modifications if not edit.get("remove")]:
            await apply_modifications(context.connection, effect["inventory_item_id"], request_id, remaining)
        changed_fields = FILLING_FIELDS.intersection(effect["changes"])
        if changed_fields:
            filling = after["sealed_technique"]
            previous = change["before"]["sealed_technique"]
            if any(previous.get(field) != filling.get(field) for field in FILLING_FIELDS):
                original = await one(
                    context.connection,
                    m.SealedTechnique,
                    m.SealedTechnique.sealed_technique_id == previous["sealed_technique_id"],
                    lock=True,
                )
                if original["consumed_at"] is not None:
                    raise ConflictError(copy_text("economy.effect_handlers.inventory.InventoryHandler.apply.text_01"))
                if any(original[field] != previous[field] for field in FILLING_FIELDS if field in previous):
                    raise ConflictError(copy_text("economy.effect_handlers.inventory.InventoryHandler.apply.text_02"))
                await context.connection.execute(
                    sa.update(m.SealedTechnique)
                    .where(
                        m.SealedTechnique.sealed_technique_id == original["sealed_technique_id"],
                        m.SealedTechnique.consumed_at.is_(None),
                    )
                    .values(consumed_at=utcnow())
                )
                replacement = {
                    column.name: original[column.name]
                    for column in m.SealedTechnique.__table__.columns
                    if column.name not in {"sealed_technique_id", "created_at", "consumed_at", "source_request_id"}
                }
                replacement.update({field: filling[field] for field in FILLING_FIELDS if field in filling})
                if filling["sealed_technique_id"] != original["sealed_technique_id"]:
                    replacement["sealed_technique_id"] = filling["sealed_technique_id"]
                await add(
                    context.connection,
                    m.SealedTechnique,
                    **replacement,
                    source_request_id=request_id,
                )
