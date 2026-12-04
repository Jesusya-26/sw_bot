"""Numeric upkeep and named control selection remain reachable in catalog editing."""

import unittest

import sqlalchemy as sa

from sw_bot.database import models as db
from tests.telegram import test_catalog_admin as flow_fixture


class TechniqueAdminOverridesTests(unittest.IsolatedAsyncioTestCase):
    setUp = flow_fixture.CatalogAdminFlowTests.setUp
    button = flow_fixture.CatalogAdminFlowTests.button
    callback = flow_fixture.CatalogAdminFlowTests.callback
    choose = flow_fixture.CatalogAdminFlowTests.choose
    text = flow_fixture.CatalogAdminFlowTests.text

    async def test_named_control_and_numeric_upkeep_are_previewed_and_saved(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.StatType).values(
                    stat_type_id=7, name="Инь", code="yin_control", kind="chakra_control", sort_order=1
                )
            )
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=1,
                    name="Перевоплощение",
                    rank="E",
                    technique_type="support",
                    technique_subtype="concealment",
                )
            )
        await self.callback("sw:catalog:combat")
        await self.choose("Перевоплощение")
        await self.choose("Основные параметры")
        await self.choose("Чакра за поддержание")
        self.button("По правилу ранга и подвида")
        await self.text("1")
        while True:
            state = await self.services.conversations.get(telegram_id=101)
            if any(value.get("path") == "fields.chakra_control_stat_id" for value in state.payload.get("choices", [])):
                break
            await self.choose("Следующие поля")
        await self.choose("Вид контроля чакры")
        await self.choose("Инь")
        await self.choose("К карточке")
        await self.choose("Проверить и сохранить")
        self.assertIn("Инь", self.message.answers[-1][0])
        self.assertNotIn("maintenance_cost_override", self.message.answers[-1][0])
        await self.choose("Сохранить изменения")
        with self.manager.engine.connect() as connection:
            row = connection.execute(sa.select(db.CombatTechnique)).mappings().one()
            self.assertEqual(1, row["maintenance_chakra_cost"])
            self.assertEqual(1, row["maintenance_cost_override"])
            self.assertEqual(7, row["chakra_control_stat_id"])


if __name__ == "__main__":
    unittest.main()
