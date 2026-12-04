"""Resolve command names to current catalog records and owned inventory instances."""

from copy import deepcopy
from decimal import Decimal

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.element_controls import control_stat_label
from sw_bot.modules.catalogs.import_contract import name_key
from sw_bot.modules.catalogs.item_access import visible_entries as visible_items
from sw_bot.modules.catalogs.lookup import lookup
from sw_bot.modules.catalogs.technique_access import visible_entries
from sw_bot.modules.characters.batch_commands import BatchCommand
from sw_bot.modules.economy.effect_handlers.contracts import EffectContext
from sw_bot.modules.economy.effect_handlers.registry import EFFECT_HANDLERS
from sw_bot.modules.economy.effects import normalize_effects
from sw_bot.modules.inventory.changes_state import projected_state


class BatchResolver:
    """Read reference data once per batch and emit ordinary reviewed effects."""

    def __init__(self, connection, character_id, actor):
        """Keep catalog matches and inventory snapshots local to one character batch."""
        self.connection = connection
        self.character_id = character_id
        self.context = EffectContext(connection, actor)
        self.stats = None
        self.catalogs = {}

    async def prepare(self, effects):
        """Resolve later item commands against the already pending inventory changes."""
        normalized = normalize_effects(effects)
        if any(effect["character_id"] != self.character_id for effect in normalized):
            raise ApplicationValidationError(copy_text("characters.batch_resolver.BatchResolver.prepare.text_01"))
        for effect in normalized:
            if effect["kind"] == "inventory":
                await EFFECT_HANDLERS["inventory"].project(self.context, effect)

    async def resolve(self, category, command: BatchCommand):
        """Dispatch a parsed command to its domain resolver and return a workflow effect."""
        if category == "inventory":
            before = deepcopy(self.context.projected)
            try:
                effects = normalize_effects(await self._inventory(command))
                for effect in effects:
                    await EFFECT_HANDLERS["inventory"].project(self.context, effect)
                return effects
            except ApplicationValidationError:
                self.context.projected = before
                raise
        if category == "stat":
            return [await self._stat(command)]
        return [await self._technique(category, command)]

    async def _catalog(self, kind, name, rank=None, *, owned=False):
        """Resolve an accessible catalog definition without guessing between duplicate names."""
        key = kind, name_key(name), rank, owned
        if key not in self.catalogs:
            rows = await lookup(self.connection, kind, name)
            if owned:
                rows = await self._owned_techniques(kind, rows)
            elif kind in {"combat", "social"}:
                rows = await visible_entries(self.connection, self.context.actor, rows, kind=kind)
            elif kind == "item":
                rows = await visible_items(self.connection, self.context.actor, rows)
            if rank is not None:
                rows = [row for row in rows if row.get("rank") == rank]
            if not rows:
                raise ApplicationValidationError(
                    copy_text("characters.batch_resolver.BatchResolver._catalog.text_01", name=name)
                    + (f" [{rank}]" if rank else "")
                    + "."
                )
            if len(rows) != 1:
                raise ApplicationValidationError(
                    copy_text("characters.batch_resolver.BatchResolver._catalog.text_02", name=name)
                )
            self.catalogs[key] = rows[0]
        return self.catalogs[key]

    async def _owned_techniques(self, kind, candidates):
        """Resolve removal and progress against this character's acquisitions."""
        catalog, acquisition = (
            (db.CombatTechnique, db.CharacterCombatTechnique)
            if kind == "combat"
            else (db.SocialTechnique, db.CharacterSocialTechnique)
        )
        key = f"{kind}_technique_id"
        identifier = getattr(catalog, key)
        return [
            dict(row)
            for row in (
                await self.connection.execute(
                    sa.select(catalog)
                    .join(acquisition, getattr(acquisition, key) == identifier)
                    .where(
                        acquisition.character_id == self.character_id,
                        identifier.in_([row[key] for row in candidates]),
                    )
                )
            ).mappings()
        ]

    async def _stat(self, command):
        """Translate one stat command to a change against the selected character."""
        if self.stats is None:
            self.stats = [dict(row) for row in (await self.connection.execute(sa.select(db.StatType))).mappings()]
        wanted = name_key(command.name)
        rows = [
            row
            for row in self.stats
            if wanted
            in {name_key(str(label)) for label in (row["name"], row["code"], control_stat_label(row)) if label}
        ]
        if len(rows) != 1:
            raise ApplicationValidationError(
                copy_text("characters.batch_resolver.BatchResolver._stat.text_01", name=command.name)
            )
        return {
            "kind": "stat",
            "character_id": self.character_id,
            "stat_type_id": rows[0]["stat_type_id"],
            "component": command.option,
            "delta": command.value,
        }

    async def _technique(self, kind, command):
        """Resolve the requested technique and build its learning or progress effect."""
        technique = await self._catalog(
            kind, command.name, command.rank, owned=command.action in {"remove", "progress"}
        )
        effect = {
            "kind": "technique",
            "character_id": self.character_id,
            "technique_kind": kind,
            f"{kind}_technique_id": technique[f"{kind}_technique_id"],
            "action": "grant" if command.action == "learning" else command.action,
        }
        if effect["action"] == "grant":
            effect["learning_status"] = "learning" if command.action == "learning" else "known"
            if kind == "combat" and command.action == "learning":
                effect["initial_training_posts"] = 0
        elif command.action == "progress":
            effect["training_posts_delta"] = int(command.value)
        return effect

    async def _state(self):
        """Load the current projected inventory state used for ordered commands."""
        return await projected_state(self.context, self.character_id)

    async def _owned(self, command):
        """Find one owned inventory entry by explicit identifier or unambiguous name."""
        state = await self._state()
        name = command.name
        identifier = None
        if "#" in name:
            name, _, suffix = name.rpartition("#")
            suffix = suffix.strip()
            if not suffix.isascii() or not suffix.isdecimal() or len(suffix) > 19 or not 0 < int(suffix) < 2**63:
                raise ApplicationValidationError(copy_text("characters.batch_resolver.BatchResolver._owned.text_01"))
            identifier = int(suffix)
            name = name.strip()
        matches = [
            row
            for row in state["items"].values()
            if row.get("retired_at") is None
            and (identifier is None or row["inventory_item_id"] == identifier)
            and (not name or name_key(row["name"]) == name_key(name))
            and (command.option is None or row.get("parent_item_id") is None and row.get("location") == command.option)
        ]
        proposed = [row for row in matches if row["inventory_item_id"] < 0]
        matches = [row for row in matches if row["inventory_item_id"] > 0]
        if not matches and proposed:
            raise ApplicationValidationError(copy_text("characters.batch_resolver.BatchResolver._owned.text_02"))
        if not matches:
            raise ApplicationValidationError(
                copy_text("characters.batch_resolver.BatchResolver._owned.text_03", name=command.name)
            )
        if len(matches) > 1 and not _same_plain_leaves(matches, state["items"].values()):
            choices = ", ".join(f"#{row['inventory_item_id']} ({_place(row)})" for row in matches[:5])
            raise ApplicationValidationError(
                copy_text("characters.batch_resolver.BatchResolver._owned.text_04", name=command.name, choices=choices)
            )
        return sorted(matches, key=lambda row: row["inventory_item_id"])

    async def _inventory(self, command):
        """Translate inventory commands into scoped add, update, move or remove effects."""
        base = {"kind": "inventory", "character_id": self.character_id}
        if command.action == "add":
            item = await self._catalog("item", command.name)
            return [
                {
                    **base,
                    "action": "add",
                    "item_template_id": item["item_template_id"],
                    "quantity": command.value,
                    "changes": _placement(command.option or "carried"),
                }
            ]
        items = await self._owned(command)
        token = (await self._state())["state_token"]
        if command.action == "move":
            return [
                {
                    **base,
                    "action": "update",
                    "inventory_item_id": item["inventory_item_id"],
                    "expected_state": token,
                    "changes": _placement(command.destination),
                }
                for item in items
            ]
        if command.action == "quantity":
            if len(items) != 1:
                raise ApplicationValidationError(
                    copy_text("characters.batch_resolver.BatchResolver._inventory.text_01")
                )
            return [
                {
                    **base,
                    "action": "update",
                    "inventory_item_id": items[0]["inventory_item_id"],
                    "expected_state": token,
                    "changes": {"quantity": command.value},
                }
            ]
        remaining = Decimal(command.value)
        if remaining > sum(Decimal(str(item["quantity"])) for item in items):
            raise ApplicationValidationError(copy_text("form_inventory.InventoryForm.writeoff.text_01"))
        effects = []
        for item in items:
            take = min(remaining, Decimal(str(item["quantity"])))
            if take:
                effects.append(
                    {
                        **base,
                        "action": "remove",
                        "inventory_item_id": item["inventory_item_id"],
                        "expected_state": token,
                        "quantity": format(take.normalize(), "f"),
                        "changes": {},
                    }
                )
                remaining -= take
        return effects


def _placement(location):
    """Move the whole concrete item to an ordinary root location."""
    return {
        "parent_item_id": None,
        "location": location,
        "placement_kind": "stored",
        "compartment_index": None,
        "equipment_slot": None,
    }


def _place(item):
    """Resolve the requested location or container within the character's inventory."""
    if item.get("parent_item_id") is not None:
        return f"внутри #{item['parent_item_id']}"
    return {"carried": "с собой", "equipped": "надето", "storage": "хранилище"}.get(
        item.get("location"), "место не указано"
    )


def _same_plain_leaves(items, inventory):
    """Group only indistinguishable ordinary leaves, never hidden modifications or containers."""
    fields = (
        "item_template_id",
        "parent_item_id",
        "location",
        "placement_kind",
        "compartment_index",
        "equipment_slot",
        "condition",
        "durability",
        "is_deployed",
    )
    forbidden = (
        "is_container",
        "modifications",
        "sealing_profile",
        "mount_host",
        "sealed_technique",
        "installation",
        "puppet_assembly",
        "remains",
    )
    parent_ids = {row.get("parent_item_id") for row in inventory}
    return all(
        not any(item.get(field) for field in forbidden)
        and item["inventory_item_id"] not in parent_ids
        and all(item.get(field) == items[0].get(field) for field in fields)
        for item in items
    )
