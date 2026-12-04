"""Structured batches resolve reviewed changes without changing accepted data."""

import unittest
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.sql.functions import count

from sw_bot.application.operations import OperationFactory
from sw_bot.database import models as db
from sw_bot.modules.characters.batch_changes import BatchChangeService
from sw_bot.modules.workflow.dossier_changes import DossierChangeService
from sw_bot.modules.workflow.service import WorkflowService
from sw_bot.shared.errors.common import AccessDeniedError
from tests.business import test_workflow as workflow_fixture
from tests.business.storage import SqlManager


class BatchChangeTests(unittest.IsolatedAsyncioTestCase):  # pylint: disable=too-many-public-methods
    manager: SqlManager
    operations: OperationFactory
    service: WorkflowService

    def setUp(self):
        workflow_fixture.WorkflowTests.setUp(self)
        self.batches = BatchChangeService(self.operations)
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.TelegramUser).values(user_id=4, telegram_id=104))
            connection.execute(
                sa.insert(db.ItemTemplate),
                [
                    {
                        "item_template_id": 1,
                        "code": "aero",
                        "is_wearable": False,
                        "name": "Аэродинамический сюрикен",
                        "weight": 1,
                        "is_stackable": True,
                    },
                    {
                        "item_template_id": 2,
                        "code": "bandage",
                        "is_wearable": False,
                        "name": "Бинты",
                        "weight": Decimal(".2"),
                        "is_stackable": True,
                    },
                    {
                        "item_template_id": 3,
                        "code": "blade",
                        "name": "Катана",
                        "weight": 10,
                        "is_stackable": False,
                        "is_wearable": True,
                    },
                ],
            )
            connection.execute(
                sa.insert(db.InventoryItem),
                [
                    {
                        "inventory_item_id": 11,
                        "character_id": 11,
                        "item_template_id": 1,
                        "quantity": 10,
                        "location": "carried",
                    },
                    {
                        "inventory_item_id": 12,
                        "character_id": 11,
                        "item_template_id": 2,
                        "quantity": 5,
                        "location": "storage",
                    },
                    {
                        "inventory_item_id": 13,
                        "character_id": 11,
                        "item_template_id": 3,
                        "quantity": 1,
                        "location": "equipped",
                    },
                ],
            )
            connection.execute(
                sa.insert(db.StatType),
                [
                    {"stat_type_id": 1, "code": "agility", "name": "Ловкость", "kind": "talent", "sort_order": 1},
                    {"stat_type_id": 2, "code": "ninjutsu", "name": "Ниндзюцу", "kind": "skill", "sort_order": 2},
                    {
                        "stat_type_id": 3,
                        "code": "wind_control",
                        "name": "Контроль Футон",
                        "kind": "chakra_control",
                        "sort_order": 3,
                    },
                ],
            )
            connection.execute(
                sa.insert(db.CharacterStat),
                [
                    {"character_id": 11, "stat_type_id": 1, "base_value": 60, "bonus_value": 0, "temporary_value": 0},
                    {"character_id": 11, "stat_type_id": 2, "base_value": 3, "bonus_value": 0, "temporary_value": 0},
                    {"character_id": 11, "stat_type_id": 3, "base_value": 2, "bonus_value": 0, "temporary_value": 0},
                ],
            )
            connection.execute(
                sa.insert(db.CombatTechnique),
                [
                    {"combat_technique_id": 1, "name": "Нити чакры", "rank": "E", "access_reviewed": True},
                    {"combat_technique_id": 2, "name": "Подмена", "rank": "D", "access_reviewed": True},
                ],
            )
            connection.execute(sa.insert(db.SocialTechnique).values(social_technique_id=1, name="Уборка"))

    async def compile(self, category, text, **kwargs):
        return await self.batches.compile(telegram_id=101, character_id=11, category=category, text=text, **kwargs)

    async def test_inventory_batch_resolves_names_and_preserves_current_state(self):
        result = await self.compile(
            "inventory",
            "Добавить аэродинамический сюрикен 5\nУдалить Бинты 2 | хранилище\nПеренести Катана | надето -> с собой",
        )
        self.assertEqual((), result.issues)
        self.assertEqual(3, result.line_count)
        self.assertEqual(3, len(result.effects))
        self.assertEqual("5", result.effects[0]["quantity"])
        self.assertEqual("carried", result.effects[0]["changes"]["location"])
        self.assertEqual(12, result.effects[1]["inventory_item_id"])
        self.assertEqual("carried", result.effects[2]["changes"]["location"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(3, connection.execute(sa.select(count()).select_from(db.InventoryItem)).scalar_one())
            self.assertEqual(0, connection.execute(sa.select(count()).select_from(db.Request)).scalar_one())

    async def test_bad_lines_reject_the_entire_batch_with_original_line_numbers(self):
        result = await self.compile("inventory", "Добавить Бинты 2\n\nДобавить Неизвестный предмет 1\nУдалить Бинты -1")
        self.assertEqual((), result.effects)
        self.assertEqual([3, 4], [issue.line_number for issue in result.issues])

    async def test_ambiguous_owned_locations_require_an_explicit_place(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=14, character_id=11, item_template_id=1, quantity=5, location="storage"
                )
            )
        result = await self.compile("inventory", "Удалить Аэродинамический сюрикен 1")
        self.assertTrue(result.issues)
        self.assertEqual((), result.effects)
        good = await self.compile("inventory", "Удалить Аэродинамический сюрикен 1 | с собой")
        self.assertFalse(good.issues)
        self.assertEqual(11, good.effects[0]["inventory_item_id"])

    async def test_signed_stat_components_and_control_names_are_resolved(self):
        result = await self.compile("stat", "Ловкость +5\nНиндзюцу +1 | бонус\nФутон −0,5 | временно")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(["base", "bonus", "temporary"], [effect["component"] for effect in result.effects])
        self.assertEqual([1, 2, 3], [effect["stat_type_id"] for effect in result.effects])
        self.assertEqual("-0.5", result.effects[2]["delta"])
        bad = await self.compile("stat", "Ловкость 5")
        self.assertTrue(bad.issues)

    async def test_combat_grant_learning_and_social_grant_use_catalog_contracts(self):
        combat = await self.compile("combat", "Добавить Нити чакры [E]\nИзучать Подмена [D]")
        self.assertFalse(combat.issues, combat.issues)
        self.assertEqual(["known", "learning"], [effect["learning_status"] for effect in combat.effects])
        self.assertEqual(0, combat.effects[1]["initial_training_posts"])
        social = await self.compile("social", "Добавить Уборка")
        self.assertFalse(social.issues, social.issues)
        self.assertEqual(1, social.effects[0]["social_technique_id"])
        self.assertTrue((await self.compile("social", "Прогресс Уборка 2")).issues)

    async def test_rank_disambiguates_techniques_and_existing_progress_is_incremental(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=3, name="Нити чакры", rank="D", access_reviewed=True
                )
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=1, status="learning", training_posts=2
                )
            )
        self.assertTrue((await self.compile("combat", "Добавить Нити чакры")).issues)
        result = await self.compile("combat", "Прогресс Нити чакры [E] 3\nПрогресс Нити чакры [E] 2")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual([3, 2], [effect["training_posts_delta"] for effect in result.effects])

    async def test_owned_hidden_combat_can_be_removed_or_advanced_without_relearning_access(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.CombatTechnique).values(access_reviewed=False))
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=1, status="learning", training_posts=2
                )
            )
        for text, action in (("Удалить Нити чакры [E]", "remove"), ("Прогресс Нити чакры [E] 3", "progress")):
            with self.subTest(action=action):
                result = await self.compile("combat", text)
                self.assertFalse(result.issues, result.issues)
                self.assertEqual(1, result.effects[0]["combat_technique_id"])
                self.assertEqual(action, result.effects[0]["action"])

    async def test_hidden_unowned_combat_is_not_resolved_for_any_batch_action(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.CombatTechnique).values(access_reviewed=False))
            connection.execute(
                sa.insert(db.Character).values(
                    character_id=12, user_id=4, name="Другой персонаж", village_id=7, status="active"
                )
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=12, combat_technique_id=1, status="known", training_posts=0
                )
            )
        for text in (
            "Добавить Нити чакры [E]",
            "Изучать Нити чакры [E]",
            "Удалить Нити чакры [E]",
            "Прогресс Нити чакры [E] 3",
        ):
            with self.subTest(text=text):
                result = await self.compile("combat", text)
                self.assertEqual((), result.effects)
                self.assertEqual(1, len(result.issues))
                self.assertIn("не найдено", result.issues[0].message)

    async def test_owned_combat_rank_disambiguation_excludes_unowned_name_matches(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.update(db.CombatTechnique).values(access_reviewed=False))
            connection.execute(
                sa.insert(db.CombatTechnique).values(
                    combat_technique_id=3, name="Нити чакры", rank="D", access_reviewed=False
                )
            )
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=1, status="known", training_posts=0
                )
            )
        owned = await self.compile("combat", "Удалить Нити чакры")
        self.assertFalse(owned.issues, owned.issues)
        self.assertEqual(1, owned.effects[0]["combat_technique_id"])
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterCombatTechnique).values(
                    character_id=11, combat_technique_id=3, status="known", training_posts=0
                )
            )
        ambiguous = await self.compile("combat", "Удалить Нити чакры")
        self.assertTrue(ambiguous.issues)
        self.assertEqual((), ambiguous.effects)
        selected = await self.compile("combat", "Удалить Нити чакры [D]")
        self.assertFalse(selected.issues, selected.issues)
        self.assertEqual(3, selected.effects[0]["combat_technique_id"])

    async def test_social_removal_uses_only_the_current_characters_acquisitions(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.SocialTechnique).values(social_technique_id=2, name="Уборка"))
            connection.execute(
                sa.insert(db.CharacterSocialTechnique).values(character_id=11, social_technique_id=2, status="known")
            )
        result = await self.compile("social", "Удалить Уборка")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(2, result.effects[0]["social_technique_id"])
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.SocialTechnique).where(db.SocialTechnique.social_technique_id == 1).values(name="Чужая")
            )
        unowned = await self.compile("social", "Удалить Чужая")
        self.assertEqual((), unowned.effects)
        self.assertIn("не найдено", unowned.issues[0].message)

    async def test_combined_existing_draft_cannot_overdraw_inventory(self):
        first = await self.compile("inventory", "Удалить Аэродинамический сюрикен 7")
        self.assertFalse(first.issues)
        second = await self.compile(
            "inventory", "Удалить Аэродинамический сюрикен 5", existing_effects=list(first.effects)
        )
        self.assertTrue(second.issues)
        self.assertEqual((), second.effects)
        self.assertEqual(1, second.issues[0].line_number)

    async def test_compiled_effects_are_submitted_and_applied_only_once_after_review(self):
        result = await self.compile(
            "inventory", "Добавить Бинты 2 | хранилище\nКоличество Аэродинамический сюрикен 4 | с собой"
        )
        self.assertFalse(result.issues, result.issues)
        request = await DossierChangeService(self.operations).submit_change(
            telegram_id=101, character_id=11, effects=list(result.effects), reason="Пакетная правка"
        )
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        await self.service.approve_request(telegram_id=102, request_id=request.request_id)
        with self.manager.engine.connect() as connection:
            current = connection.execute(
                sa.select(db.InventoryItem.quantity).where(db.InventoryItem.inventory_item_id == 11)
            ).scalar_one()
            self.assertEqual(Decimal(4), current)
            self.assertEqual(4, connection.execute(sa.select(count()).select_from(db.InventoryItem)).scalar_one())

    async def test_foreign_actor_cannot_even_resolve_a_batch(self):
        with self.assertRaises(AccessDeniedError):
            await self.batches.compile(telegram_id=104, character_id=11, category="inventory", text="Добавить Бинты 1")

    async def test_limits_and_nonfinite_numbers_are_not_partially_accepted(self):
        for text in [
            "Добавить Бинты 1\n" * 31,
            "x" * 12001,
            "Добавить Бинты NaN",
            "Добавить Бинты 1e9",
            "Добавить Бинты 0.0001",
        ]:
            with self.subTest(text=text[:30]):
                result = await self.compile("inventory", text)
                self.assertTrue(result.issues)
                self.assertEqual((), result.effects)

    async def test_identical_plain_leaves_are_consumed_in_stable_instance_order(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 11).values(quantity=1)
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=14, character_id=11, item_template_id=1, quantity=1, location="carried"
                )
            )
        result = await self.compile("inventory", "Удалить Аэродинамический сюрикен 2 | с собой")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual([11, 14], [effect["inventory_item_id"] for effect in result.effects])
        self.assertEqual(["1", "1"], [effect["quantity"] for effect in result.effects])

    async def test_different_conditions_are_not_silently_chosen_and_exact_instance_is_supported(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=14,
                    character_id=11,
                    item_template_id=1,
                    quantity=1,
                    location="carried",
                    condition="damaged",
                )
            )
        result = await self.compile("inventory", "Удалить Аэродинамический сюрикен 1 | с собой")
        self.assertTrue(result.issues)
        exact = await self.compile("inventory", "Удалить #14 1")
        self.assertFalse(exact.issues, exact.issues)
        self.assertEqual(14, exact.effects[0]["inventory_item_id"])
        mismatched = await self.compile("inventory", "Удалить Бинты #14 1")
        self.assertTrue(mismatched.issues)

    async def test_duplicate_catalog_names_are_reported_instead_of_creating_or_picking_one(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.ItemTemplate).values(
                    item_template_id=4, code="duplicate", name="Бинты", weight=1, is_stackable=True
                )
            )
        result = await self.compile("inventory", "Добавить Бинты 1")
        self.assertTrue(result.issues)
        self.assertIn("неоднозначно", result.issues[0].message)
        self.assertEqual((), result.effects)

    async def test_numbered_input_decimal_comma_and_whitespace_are_accepted(self):
        result = await self.compile("inventory", "1) добавить\tБинты 2,5 | В ХРАНИЛИЩЕ")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual("2.5", result.effects[0]["quantity"])
        self.assertEqual("storage", result.effects[0]["changes"]["location"])

    async def test_negative_result_is_rejected_without_changing_the_base_stat(self):
        result = await self.compile("stat", "Ловкость -65")
        self.assertTrue(result.issues)
        self.assertEqual((), result.effects)
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                Decimal(60),
                connection.execute(
                    sa.select(db.CharacterStat.base_value).where(db.CharacterStat.stat_type_id == 1)
                ).scalar_one(),
            )

    def _add_second_single_leaf(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.update(db.InventoryItem).where(db.InventoryItem.inventory_item_id == 11).values(quantity=1)
            )
            connection.execute(
                sa.insert(db.InventoryItem).values(
                    inventory_item_id=14, character_id=11, item_template_id=1, quantity=1, location="carried"
                )
            )

    async def test_repeated_removals_resolve_against_preceding_commands(self):
        self._add_second_single_leaf()
        result = await self.compile(
            "inventory", "Удалить Аэродинамический сюрикен 1\nУдалить Аэродинамический сюрикен 1"
        )
        self.assertFalse(result.issues, result.issues)
        self.assertEqual([11, 14], [effect["inventory_item_id"] for effect in result.effects])
        self.assertEqual(result.effects[0]["expected_state"], result.effects[1]["expected_state"])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                2,
                connection.execute(
                    sa.select(count())
                    .select_from(db.InventoryItem)
                    .where(
                        db.InventoryItem.inventory_item_id.in_([11, 14]),
                        db.InventoryItem.quantity == 1,
                        db.InventoryItem.retired_at.is_(None),
                    )
                ).scalar_one(),
            )

    async def test_pending_draft_removal_is_seen_when_resolving_new_batch(self):
        self._add_second_single_leaf()
        first = await self.compile("inventory", "Удалить #11 1")
        self.assertFalse(first.issues, first.issues)
        second = await self.compile(
            "inventory", "Удалить Аэродинамический сюрикен 1", existing_effects=list(first.effects)
        )
        self.assertFalse(second.issues, second.issues)
        self.assertEqual([14], [effect["inventory_item_id"] for effect in second.effects])
        self.assertEqual(first.effects[0]["expected_state"], second.effects[0]["expected_state"])

    async def test_move_then_remove_resolves_the_new_root_location(self):
        result = await self.compile("inventory", "Перенести Катана | надето -> с собой\nУдалить Катана 1 | с собой")
        self.assertFalse(result.issues, result.issues)
        self.assertEqual([13, 13], [effect["inventory_item_id"] for effect in result.effects])
        with self.manager.engine.connect() as connection:
            self.assertEqual(
                "equipped",
                connection.execute(
                    sa.select(db.InventoryItem.location).where(db.InventoryItem.inventory_item_id == 13)
                ).scalar_one(),
            )

    async def test_new_proposed_items_cannot_be_targeted_with_virtual_identifiers(self):
        with self.manager.engine.begin() as connection:
            connection.execute(sa.insert(db.ItemTemplate).values(item_template_id=4, code="new", name="Кунай"))
        result = await self.compile("inventory", "Добавить Кунай 1\nУдалить Кунай 1")
        self.assertEqual((), result.effects)
        self.assertEqual([2], [issue.line_number for issue in result.issues])
        self.assertIn("одобрения", result.issues[0].message)

    async def test_mixed_sections_compile_one_atomic_proposal(self):
        result = await self.compile(
            "mixed",
            "Снаряжение:\nДобавить Бинты 2 | хранилище\n"
            "Боевые техники:\nИзучать Подмена [D]\n"
            "Социальные техники:\nДобавить Уборка\nСтаты:\nЛовкость +5",
        )
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(4, result.line_count)
        self.assertEqual(["inventory", "technique", "technique", "stat"], [e["kind"] for e in result.effects])
        with self.manager.engine.connect() as connection:
            self.assertEqual(0, connection.execute(sa.select(count()).select_from(db.Request)).scalar_one())
            self.assertEqual(
                0, connection.execute(sa.select(count()).select_from(db.CharacterSocialTechnique)).scalar_one()
            )

    async def test_mixed_unheaded_commands_infer_only_unambiguous_syntax(self):
        result = await self.compile(
            "mixed",
            "Добавить Бинты 2\nЛовкость −5 | временно\n"
            "Добавить Нити чакры [E]\nИзучать Подмена [D]\nПеренести Катана | надето -> с собой",
        )
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(5, result.line_count)
        self.assertEqual(
            ["inventory", "stat", "technique", "technique", "inventory"], [e["kind"] for e in result.effects]
        )
        for text in ("Добавить Уборка", "Удалить Нити чакры"):
            with self.subTest(text=text):
                ambiguous = await self.compile("mixed", text)
                self.assertEqual((), ambiguous.effects)
                self.assertEqual([1], [issue.line_number for issue in ambiguous.issues])
                self.assertIn("раздел", ambiguous.issues[0].message.lower())

    async def test_mixed_unknown_header_and_bad_row_preserve_original_line_numbers(self):
        result = await self.compile("mixed", "Статы:\n\nДругое:\nЛовкость +1\n5) Неизвестно +1")
        self.assertEqual((), result.effects)
        self.assertEqual([3, 5], [issue.line_number for issue in result.issues])
        self.assertIn("раздел", result.issues[0].message.lower())
        self.assertEqual(2, result.line_count)

    async def test_mixed_repeated_headers_keep_sequential_pending_inventory(self):
        self._add_second_single_leaf()
        first = await self.compile("inventory", "Удалить #11 1")
        result = await self.compile(
            "mixed",
            "1) сНаРяЖеНиЕ:\nПеренести Аэродинамический сюрикен | с собой -> хранилище\n"
            "СТАТЫ:\nЛовкость +1\nСнаряжение:\nУдалить Аэродинамический сюрикен 1 | хранилище",
            existing_effects=list(first.effects),
        )
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(3, result.line_count)
        self.assertEqual([14, 14], [e["inventory_item_id"] for e in result.effects if e["kind"] == "inventory"])
        self.assertEqual(first.effects[0]["expected_state"], result.effects[0]["expected_state"])

    async def test_mixed_headers_do_not_count_towards_the_command_limit(self):
        text = "Статы:\n" * 31 + "Ловкость +1\n" * 30
        result = await self.compile("mixed", text)
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(30, result.line_count)
        self.assertEqual(30, len(result.effects))
        too_many = await self.compile("mixed", text + "Ловкость +1")
        self.assertEqual((), too_many.effects)
        self.assertEqual(31, too_many.line_count)
        self.assertTrue(too_many.issues)
        header_only = await self.compile("mixed", "Статы:\nСнаряжение:\n")
        self.assertEqual((), header_only.effects)
        self.assertEqual(0, header_only.line_count)
        self.assertTrue(header_only.issues)
        unknown_only = await self.compile("mixed", "Другое:")
        self.assertEqual([1], [issue.line_number for issue in unknown_only.issues])
        self.assertEqual(0, unknown_only.line_count)
        too_long = await self.compile("mixed", "Статы:\n" * 2001)
        self.assertTrue(too_long.issues)
        self.assertEqual((), too_long.effects)

    async def test_mixed_explicit_section_never_falls_back_to_inference(self):
        for text in ("Снаряжение:\nЛовкость +5", "Статы:\nДобавить Бинты 2"):
            with self.subTest(text=text):
                result = await self.compile("mixed", text)
                self.assertEqual((), result.effects)
                self.assertEqual([2], [issue.line_number for issue in result.issues])

    async def test_mixed_progress_ranked_removal_and_inventory_verbs_are_inferred(self):
        with self.manager.engine.begin() as connection:
            connection.execute(
                sa.insert(db.CharacterCombatTechnique),
                [
                    {"character_id": 11, "combat_technique_id": 1, "status": "learning", "training_posts": 0},
                    {"character_id": 11, "combat_technique_id": 2, "status": "known", "training_posts": 0},
                ],
            )
        result = await self.compile(
            "mixed", "Прогресс Нити чакры [E] 2\nУдалить Подмена [D]\nКоличество Бинты 4\nУдалить Бинты 1"
        )
        self.assertFalse(result.issues, result.issues)
        self.assertEqual(["progress", "remove", "update", "remove"], [e["action"] for e in result.effects])
        explicit = await self.compile("mixed", "Боевые техники:\nУдалить Подмена\nСоциальные техники:\nДобавить Уборка")
        self.assertFalse(explicit.issues, explicit.issues)
        self.assertEqual(["combat", "social"], [e["technique_kind"] for e in explicit.effects])

    async def test_mixed_domain_error_rejects_all_sections_without_writes(self):
        result = await self.compile("mixed", "Снаряжение:\nДобавить Бинты 2\nСтаты:\nЛовкость -65")
        self.assertEqual((), result.effects)
        self.assertEqual([0], [issue.line_number for issue in result.issues])
        with self.manager.engine.connect() as connection:
            self.assertEqual(3, connection.execute(sa.select(count()).select_from(db.InventoryItem)).scalar_one())
            self.assertEqual(
                Decimal(60),
                connection.execute(
                    sa.select(db.CharacterStat.base_value).where(db.CharacterStat.stat_type_id == 1)
                ).scalar_one(),
            )
