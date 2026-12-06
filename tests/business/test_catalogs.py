import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import CombatTechnique, Element, ItemTemplate, TelegramUser
from sw_bot.modules.catalogs.service import CatalogService, _reference_matches, resolve
from tests.business.storage import SqlManager


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)

    async def test_typo_is_suggested_in_search_and_import_without_automatic_binding(self):
        operations = OperationFactory(self.manager)
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(TelegramUser).values(telegram_id=101))
            conn.execute(sa.insert(ItemTemplate).values(code="throwing-kunai", name="Метательный кунай"))
        service = CatalogService(operations, None)
        query = "метатльный кунай"
        matches = await service.search_entries(telegram_id=101, kind="item", query=query)
        self.assertEqual(["Метательный кунай"], [row["name"] for row in matches])
        async with operations.by_telegram_id(101) as op:
            suggestions = await _reference_matches(op.connection, op.actor, "item", query, None)
            self.assertEqual(["Метательный кунай"], [row["name"] for row in suggestions])
            with self.assertRaises(ApplicationValidationError):
                await resolve(op.connection, "item", query, "inventory.0.name", {}, actor=op.actor)

    async def test_single_technique_name_uses_authoritative_catalog_facts(self):
        async with self.manager.transaction() as conn:
            technique_id = (
                await conn.execute(
                    sa.insert(CombatTechnique)
                    .values(name="Прорыв", activation_chakra_cost=20)
                    .returning(CombatTechnique.combat_technique_id)
                )
            ).scalar_one()
            self.assertEqual(
                technique_id,
                await resolve(
                    conn, "combat", "Прорыв", "techniques.0.name", {}, metadata={"activation_chakra_cost": "10"}
                ),
            )
            chosen = await resolve(
                conn,
                "combat",
                "Прорыв",
                "techniques.0.name",
                {"techniques.0.name": {"existing_id": technique_id}},
                metadata={"activation_chakra_cost": "10"},
            )
            self.assertEqual(technique_id, chosen)

    async def test_new_element_needs_explicit_kind_and_invalid_metadata_is_rejected(self):
        async with self.manager.transaction() as conn:
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    conn, "element", "Стихия", "elements.0", {"elements.0": {"create_new": True}}, create=True
                )
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    conn,
                    "element",
                    "Стихия",
                    "elements.0",
                    {"elements.0": {"create_new": True, "metadata": {"kind": "typo"}}},
                    create=True,
                )
            element_id = await resolve(
                conn,
                "element",
                "Стихия",
                "elements.0",
                {"elements.0": {"create_new": True, "metadata": {"kind": "kekkei_genkai"}}},
                create=True,
            )
            row = (await conn.execute(sa.select(Element.kind).where(Element.element_id == element_id))).scalar_one()
            self.assertEqual("kekkei_genkai", row)

    async def test_not_null_defaults_do_not_make_explicit_unknown_values_valid(self):
        async with self.manager.transaction() as conn:
            for kind, reference, path in [
                ("social", "Социальная", "techniques.0.name"),
                ("item", "Предмет", "inventory.0.name"),
            ]:
                with self.subTest(kind=kind), self.assertRaises(ApplicationValidationError):
                    await resolve(conn, kind, reference, path, {path: {"create_new": True}}, create=False)

    async def test_get_entry_reads_exact_id_without_search_limit(self):
        with self.manager.engine.begin() as conn:
            conn.execute(sa.insert(TelegramUser).values(telegram_id=101))
            conn.execute(
                sa.insert(Element),
                [
                    {"element_id": index, "code": f"e{index}", "name": f"Стихия {index}", "kind": "basic_element"}
                    for index in range(1, 101)
                ],
            )
        service = CatalogService(OperationFactory(self.manager), None)
        entry = await service.get_entry(telegram_id=101, kind="element", entry_id=100)
        self.assertEqual("Стихия 100", entry["name"])
