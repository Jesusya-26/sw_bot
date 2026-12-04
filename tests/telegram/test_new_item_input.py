"""Human-readable new-item and instance-improvement input stays typed and lossless."""

import unittest

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.interfaces.telegram.item_definition_input import parse_item_definition, parse_item_improvements


class NewItemInputTests(unittest.TestCase):
    def test_complete_card_and_optional_container_rules(self):
        result = parse_item_definition(
            "Вид: спецзаказ\nНазвание: Футляр\nОписание: Металлический\nЭффект: Хранит вещи\nКатегория: контейнер\nВес: 10\nМожно надевать: нет\nГруппа: нет\nКонтейнер: да\nВместимость: 30\nХранение: физическое\nРазрешено: снаряжение"
        )
        self.assertEqual(result["catalog_kind"], "special_order")
        self.assertEqual(result["container_profile"]["storage_kind"], "physical")
        self.assertIn("Хранит вещи", result["description"])
        self.assertNotIn("owner_user_id", result)

    def test_typos_and_duplicate_fields_are_not_silently_ignored(self):
        for value in ("Весс: 10", "Вес: 10\nВес: 5"):
            with self.subTest(value=value), self.assertRaises(ApplicationValidationError):
                parse_item_definition(value)

    def test_craft_and_seal_are_exclusive(self):
        with self.assertRaises(ApplicationValidationError):
            parse_item_improvements(
                "Ремесленная: Пески [C] | Автор (Нин=3) | Песок\nЗапечатанная: Порыв [B] | Автор (Нин=3) | Автор (Нин=3) | Запечатывание атакующих техник [A]"
            )

    def test_sealed_payload_and_operation_remain_distinct(self):
        result = parse_item_improvements(
            "Запечатанная: Порыв [B] | Бенико (Нин=4) | Куби (Нин=3) | Запечатывание атакующих техник [A]"
        )
        self.assertEqual(result["sealed_technique"]["technique"]["name"], "Порыв")
        self.assertEqual(result["sealed_technique"]["sealing_technique"]["name"], "Запечатывание атакующих техник")
