"""Element control catalogs retain identities without inventing personal values."""

import unittest

import sqlalchemy as sa

from sw_bot.database.models import Character, CharacterElement, CharacterStat, Element, StatType, TelegramUser
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.presentation import render_section
from sw_bot.modules.dossiers.parser import parse_dossier
from tests.business.storage import SqlManager


class ElementControlDisplayTests(unittest.TestCase):
    def test_simple_chakra_legacy_reference_uses_its_catalog_name(self):
        from sw_bot.modules.catalogs.element_controls import control_reference_name

        self.assertEqual("Простая чакра", control_reference_name("Контроль простой чакры"))
        self.assertEqual("Простая чакра", control_reference_name("Простая чакра"))

    def test_plain_and_legacy_control_labels_parse_to_the_same_reference(self):
        for old, new, expected in (
            ("Контроль Мокутона", "Мокутон", "Мокутон"),
            ("Контроль Джуина", "Джуин", "Джуин"),
            ("Контроль Футона", "Футон", "wind_control"),
            ("Контроль простой чакры", "Простая чакра", "simple_chakra_control"),
        ):
            parsed = []
            for label in (old, new):
                snapshot = parse_dossier(f"ИМЯ: Тест\nКонтроль чакры:\n{label}: 3 (+1)").candidates[0]
                self.assertEqual(1, len(snapshot.stats), label)
                parsed.append(snapshot.stats[0]["code"])
                self.assertEqual("3", snapshot.stats[0]["base"])
            self.assertEqual([expected, expected], parsed)

    def test_cards_and_full_stat_sections_use_plain_control_names(self):
        stats = [
            {"code": "wind_control", "name": "Контроль Футона", "kind": "chakra_control", "base": "3"},
            {"code": "mokuton_control", "name": "Мокутон", "kind": "chakra_control", "base": "2"},
        ]
        compact = render_dossier_category("stats", {"stats": stats})
        full = render_section("stats", stats)
        for text in (compact, full):
            self.assertIn("Футон", text)
            self.assertIn("Мокутон", text)
            self.assertNotIn("Контроль Футона", text)


class ElementControlSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)

    async def test_links_existing_control_without_replacing_sort_order_or_personal_values(self):
        from sw_bot.modules.catalogs.element_controls import sync_element_control

        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.insert(Element).values(element_id=1, code="wind", name="Футон", kind="basic_element")
            )
            await connection.execute(
                sa.insert(StatType).values(
                    stat_type_id=10, code="wind_control", name="Контроль Футона", kind="chakra_control", sort_order=77
                )
            )
            await connection.execute(sa.insert(TelegramUser).values(user_id=1, telegram_id=101))
            await connection.execute(sa.insert(Character).values(character_id=1, user_id=1, name="Тест"))
            await connection.execute(sa.insert(CharacterStat).values(character_id=1, stat_type_id=10, base_value=3))
            element = (await connection.execute(sa.select(Element))).mappings().one()
            self.assertEqual(10, await sync_element_control(connection, element))
            stat = (await connection.execute(sa.select(StatType))).mappings().one()
            self.assertEqual(
                ("Футон", "wind_control", 77, 1), (stat["name"], stat["code"], stat["sort_order"], stat["element_id"])
            )
            self.assertEqual(3, (await connection.execute(sa.select(CharacterStat.base_value))).scalar_one())

    async def test_creates_controls_for_genomes_and_juin_but_not_dojutsu_or_sakon(self):
        from sw_bot.modules.catalogs.element_controls import sync_element_controls

        async with self.manager.transaction() as connection:
            for element_id, code, name, enabled, dojutsu in (
                (1, "mokuton", "Мокутон", True, False),
                (2, "juin", "Джуин", True, False),
                (3, "sharingan", "Шаринган", True, True),
                (4, "sakon_ukon", "ДНК Сакона и Укона", True, False),
            ):
                await connection.execute(
                    sa.insert(Element).values(
                        element_id=element_id,
                        code=code,
                        name=name,
                        kind="kekkei_genkai",
                        has_chakra_control=enabled,
                        is_dojutsu=dojutsu,
                    )
                )
            await connection.execute(sa.insert(TelegramUser).values(user_id=1, telegram_id=101))
            await connection.execute(sa.insert(Character).values(character_id=1, user_id=1, name="Тест"))
            await connection.execute(sa.insert(CharacterElement).values(character_id=1, element_id=1))
            report = await sync_element_controls(connection)
            stats = (await connection.execute(sa.select(StatType).order_by(StatType.sort_order))).mappings().all()
            self.assertEqual(
                [("mokuton_control", "Мокутон", 10), ("juin_control", "Джуин", 20)],
                [(row["code"], row["name"], row["sort_order"]) for row in stats],
            )
            self.assertEqual(2, len(report["linked"]))
            self.assertEqual([], report["issues"])
            self.assertEqual(
                0, (await connection.execute(sa.select(sa.func.count()).select_from(CharacterStat))).scalar_one()
            )

    async def test_inactive_control_keeps_history_and_reports_retained_stat(self):
        from sw_bot.modules.catalogs.element_controls import sync_element_controls

        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.insert(Element).values(
                    element_id=1, code="mokuton", name="Мокутон", kind="kekkei_genkai", is_active=False
                )
            )
            await connection.execute(
                sa.insert(StatType).values(
                    stat_type_id=10,
                    code="mokuton_control",
                    name="Мокутон",
                    kind="chakra_control",
                    sort_order=10,
                    element_id=1,
                )
            )
            report = await sync_element_controls(connection)
            self.assertEqual([], report["linked"])
            self.assertEqual("disabled_element_control_retained", report["issues"][0]["code"])
            self.assertEqual(10, report["issues"][0]["stat_type_id"])
            self.assertEqual(
                1, (await connection.execute(sa.select(sa.func.count()).select_from(StatType))).scalar_one()
            )

    async def test_long_element_codes_produce_distinct_bounded_control_codes(self):
        from sw_bot.modules.catalogs.element_controls import sync_element_controls

        async with self.manager.transaction() as connection:
            for element_id, suffix in ((1, "x"), (2, "y")):
                await connection.execute(
                    sa.insert(Element).values(
                        element_id=element_id, code="a" * 63 + suffix, name=f"Геном {suffix}", kind="kekkei_genkai"
                    )
                )
            await sync_element_controls(connection)
            codes = (await connection.execute(sa.select(StatType.code))).scalars().all()
            self.assertEqual(2, len(set(codes)))
            self.assertTrue(all(len(code) <= 64 and code.endswith("_control") for code in codes))


if __name__ == "__main__":
    unittest.main()
