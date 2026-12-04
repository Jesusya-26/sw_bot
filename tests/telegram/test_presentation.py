import unittest
from decimal import Decimal
from unittest.mock import patch

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.presentation import (
    inline,
    main_keyboard,
    render_import,
    render_request,
    render_section,
    split_text,
)
from sw_bot.modules.dossiers.contracts import DossierSnapshot, ImportIssue
from sw_bot.modules.workflow.contracts import RequestDTO


class TelegramPresentationTests(unittest.TestCase):
    def test_main_menu_exposes_administration_only_for_administrator(self):
        player = Actor(1, False, False, frozenset())
        admin = Actor(2, False, False, frozenset({1}))
        with patch.dict("os.environ", WORLD_MAP_ENABLED="1"):
            player_buttons = [button.text for row in main_keyboard(player).keyboard for button in row]
        self.assertEqual(
            player_buttons, ["Мой персонаж", "Моя деревня", "Карта мира", "Мои заявки", "Помощь", "🌟 SHINOBIPASS"]
        )
        self.assertIn("Администрирование", [button.text for row in main_keyboard(admin).keyboard for button in row])
        self.assertIn(
            "Администрирование",
            [button.text for row in main_keyboard(Actor(3, False, True, frozenset())).keyboard for button in row],
        )

    def test_callback_payload_limit_counts_utf8_bytes(self):
        keyboard = inline([[("Открыть", "dossier:15")]])
        self.assertEqual(keyboard.inline_keyboard[0][0].callback_data, "dossier:15")
        for payload in ("", "а" * 33, "a" * 65):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                inline([[("Кнопка", payload)]])

    def test_profile_and_stats_have_russian_labels_and_no_private_database_fields(self):
        profile = render_section(
            "profile",
            {
                "name": "<Тест>",
                "village": "Коноха",
                "rank": "Чунин",
                "age": None,
                "status": "active",
                "user_id": 991,
                "creation_request_id": 77,
            },
        )
        self.assertIn("Имя: <Тест>", profile)
        self.assertIn("Возраст: не указано", profile)
        self.assertNotIn("user_id", profile)
        self.assertNotIn("991", profile)
        stats = render_section(
            "stats",
            [
                {
                    "name": "Ловкость",
                    "base_value": Decimal("60.000"),
                    "bonus_value": Decimal("-5.000"),
                    "temporary_value": None,
                    "total_value": None,
                }
            ],
        )
        self.assertIn("Ловкость", stats)
        self.assertIn("База: 60", stats)
        self.assertIn("Бонус: -5", stats)
        self.assertIn("Временное: не указано", stats)
        self.assertNotIn("base_value", stats)

    def test_inventory_renders_container_tree_and_modifications(self):
        rendered = render_section(
            "inventory",
            [
                {
                    "inventory_item_id": 1,
                    "parent_item_id": None,
                    "name": "Свиток",
                    "quantity": Decimal("1"),
                    "location": "carried",
                },
                {
                    "inventory_item_id": 2,
                    "parent_item_id": 1,
                    "name": "Кунай",
                    "quantity": Decimal("2"),
                    "location": None,
                    "modifications": [{"name": "Лазер", "modification_type": "seal", "description": "описание"}],
                },
            ],
        )
        self.assertIn("• Свиток ×1", rendered)
        self.assertIn("  • Кунай ×2", rendered)
        self.assertIn("Лазер", rendered)
        self.assertIn("Печать", rendered)
        self.assertNotIn("inventory_item_id", rendered)

    def test_import_preview_reports_profile_values_and_human_warnings(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {"name": "Куби", "village": "konoha", "rank": "chunin"},
                "classes": ["A", "A"],
                "unrecognized_blocks": ["Неясный текст"],
            }
        )
        result = render_import(
            snapshot.to_dict(),
            [
                ImportIssue("missing", "x", "Укажите количество", True),
                {"message": "Проверьте описание", "blocking": False},
            ],
        )
        self.assertIn("Куби", result)
        self.assertIn("Класс: A, A", result)
        self.assertIn("Возраст: не указано", result)
        self.assertIn("Укажите количество", result)
        self.assertIn("Неясный текст", result)
        self.assertNotIn("schema_version", result)

    def test_import_preview_groups_missing_fields_by_meaning_and_affected_items(self):
        snapshot = {
            "profile": {"name": "Герой"},
            "inventory": [{"name": name} for name in ("Катана", "Шлем", "Кунай")],
        }
        issues = [
            ImportIssue(
                "required_field",
                f"inventory.{index}.sealing_profile.source_feature_key",
                "Параметр личного запечатывания требует подтверждения.",
                True,
            )
            for index in range(3)
        ]
        issues.extend(
            [
                issues[0],
                ImportIssue(
                    "required_field",
                    "inventory.0.sealing_profile.carrier_size_class",
                    "Параметр личного запечатывания требует подтверждения.",
                    True,
                ),
                ImportIssue(
                    "required_field",
                    "inventory.1.sealed_technique.sealing_technique",
                    "Укажите технику, которой запечатана полезная нагрузка.",
                    True,
                ),
            ]
        )
        rendered = render_import(snapshot, issues)
        self.assertEqual(rendered.count("Основание личного запечатывания"), 1)
        self.assertIn("3 предмета", rendered)
        self.assertIn("Катана, Шлем, ещё 1", rendered)
        self.assertIn("Размер носителя", rendered)
        self.assertIn("Техника запечатывания", rendered)
        self.assertIn("Возможности и наполнение предметов", rendered)
        self.assertNotIn("inventory.0", rendered)
        self.assertNotIn("source_feature_key", rendered)
        self.assertNotIn("Параметр личного запечатывания требует подтверждения.", rendered)

    def test_import_preview_keeps_every_distinct_blocker_and_its_severity(self):
        issues = [
            ImportIssue("conflict", "profile.name", "Совпадает имя", False),
            ImportIssue("conflict", "profile.name", "Совпадает имя", True),
            ImportIssue("conflict", "profile.name", "Совпадает имя", True),
            ImportIssue("invalid", "wallet_ryo", "Недопустимый баланс", True),
        ]
        rendered = render_import({}, issues)
        self.assertEqual(rendered.count("Нужно исправить: Совпадает имя"), 1)
        self.assertEqual(rendered.count("Проверьте: Совпадает имя"), 1)
        self.assertIn("Нужно исправить: Недопустимый баланс", rendered)

    def test_import_preview_is_compact_with_many_seals_but_inventory_keeps_details(self):
        inventory = [
            {
                "key": f"item-{index}",
                "name": f"Предмет {index} с запечатанной техникой",
                "quantity": "1",
                "sealing_profile": {
                    "source_feature_name": "Особый талант",
                    "allowed_character": "self",
                    "allows_techniques": True,
                    "max_technique_rank": "B",
                    "compartment_count": 1,
                    "supports_stasis": False,
                },
                "sealed_technique": {"technique": {"name": "Вспышка", "rank": "B"}},
            }
            for index in range(7)
        ]
        issues = [
            ImportIssue("required_field", f"inventory.{index}.sealing_profile.{field}", "Подтвердите параметр", True)
            for index in range(7)
            for field in ("source_feature_key", "carrier_size_class", "equivalent_paper_grade")
        ]
        preview = render_import({"inventory": inventory}, issues)
        self.assertEqual(len(split_text(preview)), 1)
        self.assertNotIn("Личное запечатывание: 7", preview)
        self.assertNotIn("Запечатанная техника: Вспышка", preview)
        self.assertNotIn("Пользователь: Владелец досье", preview)
        detailed = render_section("inventory", inventory)
        self.assertIn("• Предмет 0 с запечатанной техникой ×1 — техники 1/1\n", detailed)
        self.assertIn("  • Вспышка [B] — запечатанная", detailed)
        self.assertIn("Основание: Особый талант", detailed)
        self.assertNotIn("Вместимость: не указано", detailed)
        self.assertNotIn("Отсеков: 1", detailed)
        self.assertNotIn("Стазис: нет", detailed)

    def test_request_card_shows_status_reason_sources_and_post_details(self):
        request = RequestDTO(
            15,
            "post",
            "rejected",
            4,
            7,
            2,
            description="История",
            payload={"post_type": "solo", "url": "https://example.org/post", "source_ids": [1, 2]},
            review_note="Добавьте ссылку на контекст",
        )
        rendered = render_request(request)
        self.assertIn("№15", rendered)
        self.assertIn("Отклонена", rendered)
        self.assertIn("Добавьте ссылку на контекст", rendered)
        self.assertIn("https://example.org/post", rendered)
        self.assertIn("Исходников: 2", rendered)
        self.assertNotIn("submitter_user_id", rendered)
        self.assertNotIn("source_ids", rendered)

    def test_long_messages_split_without_losing_content_or_exceeding_utf16_limit(self):
        for text, limit in [("Первая строка\nВторая строка\nТретья", 15), ("д" * 70, 15), ("🔥" * 100, 25)]:
            with self.subTest(limit=limit):
                chunks = split_text(text, limit)
                self.assertEqual("".join(chunks), text)
                self.assertTrue(all(len(chunk.encode("utf-16-le")) // 2 <= limit for chunk in chunks))
        self.assertEqual(split_text(""), ())
        with self.assertRaises(ValueError):
            split_text("x", 0)


if __name__ == "__main__":
    unittest.main()
