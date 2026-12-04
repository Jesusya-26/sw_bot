"""Equipped item modifiers are read-time temporary components, never stored stat edits."""

from datetime import datetime, timezone
from decimal import Decimal
from unittest import IsolatedAsyncioTestCase

import sqlalchemy as sa
from sqlalchemy.sql.functions import count as sql_count

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.characters.exports import dossier_signature
from sw_bot.modules.characters.queries import CharacterReadService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business.storage import SqlManager


class EquippedStatTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        self.service = CharacterReadService(OperationFactory(self.manager))
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.TelegramUser), [{"user_id": 1, "telegram_id": 101}, {"user_id": 2, "telegram_id": 102}]
            )
            conn.execute(sa.insert(db.Character).values(character_id=11, user_id=1, name="Персонаж"))
            conn.execute(
                sa.insert(db.StatType),
                [
                    {"stat_type_id": 1, "code": "agility", "name": "Ловкость", "kind": "talent", "sort_order": 1},
                    {"stat_type_id": 2, "code": "perception", "name": "Восприятие", "kind": "talent", "sort_order": 2},
                ],
            )
            conn.execute(
                sa.insert(db.CharacterStat).values(
                    character_id=11, stat_type_id=1, base_value=60, bonus_value=0, temporary_value=2
                )
            )

    def item(
        self,
        identifier,
        name,
        modifiers=None,
        *,
        base=None,
        location="equipped",
        parent=None,
        quantity=1,
        retired=False,
    ):
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=identifier,
                    code=f"item_{identifier}",
                    name=name,
                    weight=1,
                    equipped_stat_modifiers=modifiers,
                    base_template_id=base,
                )
            )
            conn.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=identifier,
                    character_id=11,
                    item_template_id=identifier,
                    quantity=quantity,
                    location=None if parent else location,
                    parent_item_id=parent,
                    retired_at=datetime.now(timezone.utc) if retired else None,
                )
            )

    async def dossier(self):
        return await self.service.get_dossier(telegram_id=101, character_id=11)

    async def stat(self, code="agility"):
        return next(row for row in (await self.dossier()).sections["stats"] if row["code"] == code)

    async def test_stats_section_loads_worn_modifiers_without_hydrating_the_full_inventory(self):
        self.item(20, "Доспех", {"agility": -5}, location="storage")
        self.item(21, "ЧП", None, base=20)
        full = await self.dossier()
        queries = []

        def record_query(_connection, _cursor, sql, _parameters, _context, _executemany):
            queries.append(sql)

        sa.event.listen(self.manager.engine, "before_cursor_execute", record_query)
        try:
            partial = await self.service.get_section(telegram_id=101, character_id=11, section="stats")
        finally:
            sa.event.remove(self.manager.engine, "before_cursor_execute", record_query)
        self.assertEqual(partial, full.sections["stats"])
        self.assertEqual(partial[0]["temporary_value"], Decimal("-3"))
        self.assertFalse(any("item_modifications" in sql or "sealed_techniques" in sql for sql in queries))

    async def test_armor_penalty_is_added_to_temporary_component_without_writing_stats(self):
        self.item(20, "Доспех", {"agility": -5})
        first = await self.stat()
        self.assertEqual(Decimal(-3), first["temporary_value"])
        self.assertEqual(Decimal(2), first["stored_temporary_value"])
        self.assertEqual(Decimal(-5), first["equipment_temporary_value"])
        self.assertEqual(Decimal(57), first["total_value"])
        self.assertEqual("Доспех", first["equipment_sources"][0]["name"])
        self.assertEqual(first, await self.stat())
        with self.manager.engine.connect() as conn:
            self.assertEqual(Decimal(2), conn.execute(sa.select(db.CharacterStat.temporary_value)).scalar_one())

    async def test_each_worn_unit_contributes_and_opposing_sources_remain_visible(self):
        self.item(20, "Доспех", {"agility": -5}, quantity=2)
        self.item(21, "Костюм", {"agility": 5})
        stat = await self.stat()
        self.assertEqual(Decimal(-3), stat["temporary_value"])
        self.assertEqual(2, len(stat["equipment_sources"]))
        self.assertEqual(Decimal(-10), stat["equipment_sources"][0]["value"])

    async def test_carried_stored_nested_and_retired_items_have_no_effect(self):
        self.item(20, "С собой", {"agility": 5}, location="carried")
        self.item(21, "На складе", {"agility": 5}, location="storage")
        self.item(22, "Внутри", {"agility": 5}, parent=20)
        self.item(23, "Списан", {"agility": 5}, retired=True)
        stat = await self.stat()
        self.assertEqual(Decimal(2), stat["temporary_value"])
        self.assertEqual([], stat["equipment_sources"])

    async def test_catalog_deactivation_does_not_disable_previously_owned_worn_gear(self):
        self.item(20, "Доспех", {"agility": -5})
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.ItemTemplate).values(is_active=False))
        self.assertEqual(Decimal(-3), (await self.stat())["temporary_value"])

    async def test_cp_variant_inherits_once_and_explicit_empty_or_override_wins(self):
        self.item(20, "Доспех", {"agility": -5}, location="storage")
        self.item(21, "ЧП", None, base=20)
        self.assertEqual(Decimal(-3), (await self.stat())["temporary_value"])
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 21)
                .values(equipped_stat_modifiers={})
            )
        self.assertEqual(Decimal(2), (await self.stat())["temporary_value"])
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 21)
                .values(equipped_stat_modifiers={"agility": -2})
            )
        self.assertEqual(Decimal(0), (await self.stat())["temporary_value"])

    async def test_unknown_stored_components_stay_unknown_with_visible_equipment_contribution(self):
        self.item(20, "Доспех", {"agility": -5})
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.CharacterStat).values(temporary_value=None))
        stat = await self.stat()
        self.assertIsNone(stat["temporary_value"])
        self.assertIsNone(stat["stored_temporary_value"])
        self.assertIsNone(stat["total_value"])
        self.assertEqual(Decimal(-5), stat["equipment_temporary_value"])

    async def test_missing_stat_row_is_projected_as_unknown_and_is_not_inserted(self):
        self.item(20, "Шлем", {"perception": -5})
        stat = await self.stat("perception")
        self.assertIsNone(stat["base_value"])
        self.assertIsNone(stat["temporary_value"])
        self.assertEqual(Decimal(-5), stat["equipment_temporary_value"])
        with self.manager.engine.connect() as conn:
            self.assertEqual(1, conn.execute(sa.select(sql_count()).select_from(db.CharacterStat)).scalar_one())

    async def test_unequipping_and_catalog_changes_invalidate_export_signature(self):
        self.item(20, "Доспех", {"agility": -5})
        before = await self.dossier()
        signature = dossier_signature(before, "test")
        with self.manager.engine.begin() as conn:
            conn.execute(
                sa.update(db.ItemTemplate)
                .where(db.ItemTemplate.item_template_id == 20)
                .values(equipped_stat_modifiers={"agility": -6})
            )
        self.assertNotEqual(signature, dossier_signature(await self.dossier(), "test"))
        with self.manager.engine.begin() as conn:
            conn.execute(sa.update(db.InventoryItem).values(location="storage"))
        after = await self.dossier()
        self.assertEqual(
            Decimal(2), next(row for row in after.sections["stats"] if row["code"] == "agility")["temporary_value"]
        )
        self.assertNotEqual(signature, dossier_signature(after, "test"))

    async def test_inventory_modifiers_do_not_bypass_dossier_access(self):
        self.item(20, "Доспех", {"agility": -5})
        with self.assertRaises(AccessDeniedError):
            await self.service.get_dossier(telegram_id=102, character_id=11)
