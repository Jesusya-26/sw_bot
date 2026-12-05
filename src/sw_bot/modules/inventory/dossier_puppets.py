"""Organize a character's existing inventory modules into personal puppets."""

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.modules.workflow.storage import add


def _modules(character_id):
    """Select eligible module stacks and their optional puppet assignment."""
    item, template, profile = db.InventoryItem, db.ItemTemplate, db.PuppetComponentProfile
    assigned = db.DossierPuppetModule
    return (
        sa.select(item.inventory_item_id, template.name, item.quantity, profile.slot_cost, assigned.puppet_id)
        .join(template, template.item_template_id == item.item_template_id)
        .join(profile, profile.item_template_id == item.item_template_id)
        .outerjoin(assigned, assigned.inventory_item_id == item.inventory_item_id)
        .where(
            item.character_id == character_id,
            item.retired_at.is_(None),
            item.parent_item_id.is_(None),
            item.is_deployed.is_(False),
            ~sa.exists().where(
                db.PuppetInstallation.component_item_id == item.inventory_item_id,
                db.PuppetInstallation.removed_at.is_(None),
            ),
            ~sa.exists().where(
                db.ItemMountInstallation.component_item_id == item.inventory_item_id,
                db.ItemMountInstallation.removed_at.is_(None),
            ),
        )
    )


class DossierPuppets:
    """Keep personal storage independent from catalog definitions and game inventory mutations."""

    def __init__(self, operations):
        """Use actor-scoped database operations for every read and change."""
        self._operations = operations

    @staticmethod
    async def _character(operation, *, lock=False):
        """Resolve the actor's current character and optionally lock the record."""
        query = sa.select(db.Character.character_id).where(
            db.Character.user_id == operation.actor.user_id, db.Character.status == "active"
        )
        if lock:
            query = query.with_for_update()
        character_id = (await operation.connection.execute(query)).scalar_one_or_none()
        if character_id is None:
            raise ConflictError("У тебя пока нет активного персонажа.")
        return character_id

    async def list(self, telegram_id):
        """Return all personal puppets and eligible stacks with current slot totals."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection = operation.connection
            character_id = await self._character(operation)
            puppet = db.DossierPuppet
            rows = await connection.execute(
                sa.select(puppet).where(puppet.character_id == character_id).order_by(puppet.puppet_id)
            )
            puppets = {
                row["puppet_id"]: {
                    "id": str(row["puppet_id"]),
                    "name": row["name"],
                    "description": row["description"],
                    "slots": 0,
                    "modules": [],
                }
                for row in rows.mappings()
            }
            modules = await connection.execute(
                _modules(character_id).order_by(db.ItemTemplate.name, db.InventoryItem.inventory_item_id)
            )
            available = []
            for item_id, name, quantity, slot_cost, puppet_id in modules:
                row = {"id": str(item_id), "name": name, "quantity": quantity, "slots": quantity * slot_cost}
                if puppet_id in puppets:
                    assembly = puppets[puppet_id]
                    assembly["modules"].append(row)
                    assembly["slots"] += row["slots"]
                else:
                    available.append(row)
            return {"puppets": list(puppets.values()), "available": available}

    async def create(self, telegram_id, name, description):
        """Create an optional, initially empty personal puppet."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            character_id = await self._character(operation, lock=True)
            puppet_id = await add(
                operation.connection, db.DossierPuppet, character_id=character_id, name=name, description=description
            )
            return str(puppet_id)

    async def move(self, telegram_id, item_id, puppet_id):
        """Move a stack to another personal puppet or return it to unassigned inventory."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            connection = operation.connection
            character_id = await self._character(operation, lock=True)
            assigned = db.DossierPuppetModule
            assignment = sa.delete(assigned).where(
                assigned.inventory_item_id == item_id, assigned.character_id == character_id
            )
            if puppet_id is not None:
                puppet = db.DossierPuppet
                exists = (
                    await connection.execute(
                        sa.select(puppet.puppet_id).where(
                            puppet.puppet_id == puppet_id, puppet.character_id == character_id
                        )
                    )
                ).scalar_one_or_none()
                if exists is None:
                    raise ApplicationValidationError("Марионетка отсутствует в досье персонажа.")
                module = (
                    await connection.execute(
                        _modules(character_id)
                        .where(db.InventoryItem.inventory_item_id == item_id)
                        .with_for_update(of=db.InventoryItem)
                    )
                ).first()
                if module is None:
                    raise ApplicationValidationError("Этот модуль недоступен для марионетки.")
            await connection.execute(assignment)
            if puppet_id is not None:
                await connection.execute(
                    sa.insert(assigned).values(
                        inventory_item_id=item_id, character_id=character_id, puppet_id=puppet_id
                    )
                )
