"""Class references preserve specialization and explicit per-acquisition choices."""

import unittest

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.database import models as db
from sw_bot.modules.catalogs.service import lookup, resolve
from tests.business.storage import SqlManager


class ClassReferenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = SqlManager()
        self.addCleanup(self.manager.engine.dispose)
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ShinobiClass),
                [
                    {"class_id": 1, "code": "ranged_fighter", "name": "Боец дальнего боя"},
                    {"class_id": 2, "code": "ranged_fighter_ninjutsu", "name": "Боец дальнего боя (Ниндзюцу)"},
                    {"class_id": 3, "code": "ranged_fighter_kenjutsu", "name": "Боец дальнего боя (Кендзюцу)"},
                    {"class_id": 4, "code": "ranged_fighter_genjutsu", "name": "Боец дальнего боя (Гендзюцу)"},
                    {"class_id": 5, "code": "puppeteer", "name": "Кукловод"},
                ],
            )

    async def test_family_name_requires_explicit_specialization_instead_of_legacy_generic(self):
        async with self.manager.transaction() as connection:
            rows = await lookup(connection, "class", "Боец дальнего боя")
            self.assertEqual([2, 3, 4], [row["class_id"] for row in rows])
            with self.assertRaises(ApplicationValidationError):
                await resolve(connection, "class", "Боец дальнего боя", "classes.0", {})
            selected = await resolve(
                connection, "class", "Боец дальнего боя", "classes.0", {"classes.0": {"existing_id": 3}}
            )
            self.assertEqual(3, selected)

    async def test_source_alias_and_abbreviated_specialization_resolve_without_duplicates(self):
        async with self.manager.transaction() as connection:
            for reference, identifier in (
                ("Мастер Марионеток", 5),
                ("  боец дальнего боя ( нин ) ", 2),
                ("ranged_fighter_genjutsu", 4),
            ):
                with self.subTest(reference=reference):
                    rows = await lookup(connection, "class", reference)
                    self.assertEqual([identifier], [row["class_id"] for row in rows])

    async def test_family_still_needs_specialization_when_only_one_candidate_exists(self):
        async with self.manager.transaction() as connection:
            await connection.execute(sa.delete(db.ShinobiClass).where(db.ShinobiClass.class_id.in_([3, 4])))
            for resolution in ({}, {"classes.0": {"create_new": True}}):
                with self.subTest(resolution=resolution), self.assertRaises(ApplicationValidationError):
                    await resolve(connection, "class", "Боец дальнего боя", "classes.0", resolution)

    async def test_custom_class_is_resolved_by_its_own_name_without_becoming_a_specialization(self):
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.insert(db.ShinobiClass).values(class_id=9, code="custom_nin", name="Особый боец (Ниндзюцу)")
            )
            rows = await lookup(connection, "class", "Особый боец (Ниндзюцу)")
            self.assertEqual([9], [row["class_id"] for row in rows])

    async def test_inactive_class_cannot_be_matched_or_explicitly_selected_for_a_new_import(self):
        async with self.manager.transaction() as connection:
            await connection.execute(
                sa.update(db.ShinobiClass).where(db.ShinobiClass.class_id == 2).values(is_active=False)
            )
            for reference in ("ranged_fighter_ninjutsu", "Боец дальнего боя (Ниндзюцу)"):
                with self.subTest(reference=reference):
                    self.assertEqual([], await lookup(connection, "class", reference))
            self.assertEqual(
                [3, 4], [row["class_id"] for row in await lookup(connection, "class", "Боец дальнего боя")]
            )
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    connection,
                    "class",
                    "Боец дальнего боя (Ниндзюцу)",
                    "classes.0",
                    {"classes.0": {"existing_id": 2}},
                )
            with self.assertRaises(ApplicationValidationError):
                await resolve(
                    connection,
                    "class",
                    "Новый класс",
                    "classes.0",
                    {"classes.0": {"create_new": True, "metadata": {"is_active": False}}},
                    create=True,
                )


class ClassBonusTests(unittest.TestCase):
    def test_ninjutsu_requires_an_explicit_basic_element_for_each_acquisition(self):
        from sw_bot.modules.catalogs.class_rules import acquisition_bonuses

        for element in (None, "yin", "yang", "simple_chakra", "unknown"):
            with self.subTest(element=element), self.assertRaises(ValueError):
                acquisition_bonuses("ranged_fighter_ninjutsu", basic_element=element)
        self.assertEqual(
            {"ninjutsu": {"value": 1, "cap": 1}, "fire_control": {"value": 1, "cap": 0}},
            acquisition_bonuses("ranged_fighter_ninjutsu", basic_element="fire"),
        )
        self.assertEqual(
            {"ninjutsu": {"value": 1, "cap": 1}, "water_control": {"value": 1, "cap": 0}},
            acquisition_bonuses("ranged_fighter_ninjutsu", basic_element="water"),
        )

    def test_each_fighter_specialization_has_its_own_skill_and_chakra_control(self):
        from sw_bot.modules.catalogs.class_rules import acquisition_bonuses

        for code, skill, control in (
            ("ranged_fighter_kenjutsu", "kenjutsu", "yang_control"),
            ("ranged_fighter_genjutsu", "genjutsu", "yin_control"),
            ("melee_fighter_taijutsu", "taijutsu", "yang_control"),
            ("melee_fighter_kenjutsu", "kenjutsu", "yang_control"),
            ("melee_fighter_endurance", "endurance", "simple_chakra_control"),
        ):
            with self.subTest(code=code):
                self.assertEqual(
                    {skill: {"value": 1, "cap": 1}, control: {"value": 1, "cap": 0}},
                    acquisition_bonuses(code),
                )

    def test_unconfirmed_numeric_bonuses_are_not_invented(self):
        from sw_bot.modules.catalogs.class_rules import CLASS_DEFINITIONS, acquisition_bonuses

        definitions = {entry["code"]: entry for entry in CLASS_DEFINITIONS}
        self.assertEqual(9, len(definitions))
        for code in ("medic", "sensor", "puppeteer"):
            with self.subTest(code=code):
                self.assertTrue(definitions[code]["description"])
                self.assertEqual({}, acquisition_bonuses(code))

    def test_unrelated_element_choice_is_rejected_and_custom_class_has_no_implicit_bonus(self):
        from sw_bot.modules.catalogs.class_rules import acquisition_bonuses, class_reference_codes

        with self.assertRaises(ValueError):
            acquisition_bonuses("melee_fighter_kenjutsu", basic_element="fire")
        self.assertEqual({}, acquisition_bonuses("custom_nin"))
        self.assertEqual((), class_reference_codes("Особый боец (Ниндзюцу)"))
        self.assertEqual(
            ("melee_fighter_taijutsu", "melee_fighter_kenjutsu", "melee_fighter_endurance"),
            class_reference_codes("Боец ближнего боя"),
        )

    def test_bonus_results_are_independent_and_repeat_acquisitions_stack(self):
        from sw_bot.modules.catalogs.class_rules import acquisition_bonuses

        totals = {}
        for _ in range(2):
            for stat, bonus in acquisition_bonuses("melee_fighter_kenjutsu").items():
                target = totals.setdefault(stat, {"value": 0, "cap": 0})
                for component, value in bonus.items():
                    target[component] += value
        self.assertEqual({"kenjutsu": {"value": 2, "cap": 2}, "yang_control": {"value": 2, "cap": 0}}, totals)
        altered = acquisition_bonuses("melee_fighter_kenjutsu")
        altered["kenjutsu"]["value"] = 999
        self.assertEqual(1, acquisition_bonuses("melee_fighter_kenjutsu")["kenjutsu"]["value"])


if __name__ == "__main__":
    unittest.main()
