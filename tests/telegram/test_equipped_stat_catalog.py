"""Worn-equipment bonuses can be edited with named stats through Telegram."""

# The shared flow fixture initializes manager, services and message in the delegated setUp.
# pylint: disable=no-member

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.telegram import test_catalog_admin as flow_fixture


class EquippedStatCatalogFlowTests(unittest.IsolatedAsyncioTestCase):
    button = flow_fixture.CatalogAdminFlowTests.button
    callback = flow_fixture.CatalogAdminFlowTests.callback
    choose = flow_fixture.CatalogAdminFlowTests.choose
    text = flow_fixture.CatalogAdminFlowTests.text
    open_items = flow_fixture.CatalogAdminFlowTests.open_items

    def setUp(self):
        flow_fixture.CatalogAdminFlowTests.setUp(self)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=1,
                    code="agility",
                    name="Ловкость",
                    kind="talent",
                    sort_order=1,
                )
            )

    async def test_named_multiline_bonus_is_previewed_and_saved_without_json(self):
        await self.open_items()
        await self.choose("Кунай")
        await self.choose("Описание и бонусы")
        await self.choose("Бонусы характеристик при ношении")
        self.assertIn("Ловкость: -5", self.message.answers[-1][0])
        await self.text("Ловкость: -5")
        self.assertIn("Ловкость: -5", self.message.answers[-1][0])
        self.assertNotIn("agility", self.message.answers[-1][0])
        await self.choose("К карточке")
        await self.choose("Проверить и сохранить")
        self.assertIn("Ловкость: -5", self.message.answers[-1][0])
        await self.choose("Сохранить изменения")
        with self.manager.engine.connect() as connection:
            value = connection.execute(sa.select(db.ItemTemplate.equipped_stat_modifiers)).scalar_one()
        self.assertEqual({"agility": -5}, value)

    async def test_explicit_no_bonus_keeps_empty_override(self):
        await self.open_items()
        await self.choose("Кунай")
        await self.choose("Описание и бонусы")
        await self.choose("Бонусы характеристик при ношении")
        await self.text("нет")
        state = await self.services.conversations.get(telegram_id=101)
        self.assertEqual({}, state.payload["values"]["fields"]["equipped_stat_modifiers"])
