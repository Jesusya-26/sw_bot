"""Compact dossier views preserve player data without catalog diagnostics."""

import unittest

from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category


class CompactDossierTests(unittest.TestCase):
    def test_categories_match_the_player_dossier_and_features_are_separate(self):
        self.assertEqual(
            list(DOSSIER_CATEGORIES),
            ["overview", "equipment", "combat", "social", "stats", "statistics", "features"],
        )
        sections = {
            "profile": {"name": "Аки", "village": "konoha", "age": 17},
            "development": {"classes": [{"name": "Медик"}], "elements": [{"name": "Суйтон"}]},
            "features": [{"name": "Ночная память", "description": "Помнит увиденное во сне."}],
        }
        overview = render_dossier_category("overview", sections)
        self.assertIn("Имя: Аки", overview)
        self.assertIn("Деревня: Конохагакуре", overview)
        self.assertIn("Класс: Медик", overview)
        self.assertIn("Стихии: Суйтон", overview)
        self.assertNotIn("Ночная память", overview)
        self.assertIn("Помнит увиденное во сне.", render_dossier_category("features", sections))

    def test_inventory_is_compact_and_keeps_authors_modifications_and_nested_items(self):
        sections = {
            "wallet": {"wallet_ryo": 0},
            "inventory": [
                {
                    "key": "blade",
                    "name": "Катана с техникой «Волна [B]»",
                    "quantity": "1",
                    "weight": "10",
                    "weapon_class": 4,
                    "location": "carried",
                    "description": "Катана с техникой «Волна [B]» ×1 (10)\nКО: 4\nАвтор: Нори",
                    "modifications": [
                        {
                            "name": "Волна [B]",
                            "author": "Нори",
                            "properties": {},
                            "author_character_id": 3,
                            "author_name": "Нори",
                            "author_ninjutsu": 4,
                        }
                    ],
                    "sealing_profile": {"allows_items": True, "supports_stasis": False},
                },
                {"key": "bag", "name": "Рюкзак", "quantity": "1", "location": "equipped", "weight": "0"},
                {
                    "key": "bandages",
                    "parent_key": "bag",
                    "name": "Бинты",
                    "quantity": "5",
                    "weight": "0.2",
                    "location": "equipped",
                    "placement_kind": "stored",
                },
                {"key": "medicine", "name": "Мазь", "quantity": "2", "weight": "1", "location": "storage"},
            ],
        }
        text = render_dossier_category("equipment", sections)
        for expected in (
            "Кошелёк: 0 рё",
            "С собой (10/100):",
            "Надето:",
            "В хранилище:",
            "Бинты ×5 (1)",
            "КО: 4",
            "Автор: Нори",
            "В «Рюкзак» — вес 1/?:",
        ):
            self.assertIn(expected, text)
        self.assertEqual(text.count("• Катана ×1"), 1)
        self.assertIn("  • Волна [B] — ремесленная", text)
        self.assertEqual(text.count("Автор: Нори"), 1)
        for unwanted in ("Разрешено:", "Стазис:", "Вес единицы:", "Цена", "is_container", "Шаблон:"):
            self.assertNotIn(unwanted, text)

    def test_missing_item_weight_is_not_displayed_as_zero_and_all_unkeyed_items_survive(self):
        text = render_dossier_category(
            "equipment", {"inventory": [{"name": "Верёвка", "quantity": "1"}, {"name": "Ключ", "quantity": "2"}]}
        )
        self.assertIn("Верёвка ×1", text)
        self.assertIn("Ключ ×2", text)
        self.assertNotIn("(0)", text)

    def test_techniques_are_separated_without_losing_source_descriptions(self):
        description = "Первое условие.\n" + "Важное продолжение. " * 300
        techniques = [
            {
                "kind": "combat",
                "name": "Волна",
                "rank": "B",
                "status": "known",
                "training_posts": 0,
                "description": description,
                "technique_type": "attack",
                "activation_chakra_cost": 2,
            },
            {"kind": "social", "name": "Довод", "description": "Ограничение: один раз за бой."},
        ]
        combat = render_dossier_category("combat", {"techniques": techniques})
        social = render_dossier_category("social", {"techniques": techniques})
        self.assertIn("Волна [B]\nВид: Атакующая\nОписание: " + description, combat)
        self.assertNotIn("Довод", combat)
        self.assertNotIn("Постов изучения", combat)
        self.assertNotIn("Тип боевой", combat)
        self.assertIn("Довод\nОграничение: один раз за бой.", social)
        self.assertNotIn("Волна", social)

    def test_accepted_techniques_mapping_and_learning_progress_are_supported(self):
        text = render_dossier_category(
            "combat",
            {
                "techniques": {
                    "combat": [{"name": "Порыв", "learning_status": "learning", "training_posts_count": 2}],
                    "social": [{"name": "Речь"}],
                }
            },
        )
        self.assertIn("Порыв", text)
        self.assertIn("Изучается: 2 поста", text)
        self.assertNotIn("Речь", text)

    def test_stat_components_keep_permanent_and_temporary_bonuses_distinct(self):
        text = render_dossier_category(
            "stats",
            {
                "stats": [
                    {"code": "yin_control", "base": "3", "bonus": "1", "temporary": "-2"},
                    {"name": "Ловкость", "base_value": "60", "bonus_value": "0", "temporary_value": "0"},
                ]
            },
        )
        self.assertIn("Инь: 3 (+1; временно −2)", text)
        self.assertIn("Ловкость: 60", text)
        self.assertNotIn("Итого: 2", text)

    def test_statistics_show_actual_reputation_battles_missions_and_team(self):
        text = render_dossier_category(
            "statistics",
            {
                "reputation": [{"village": "konoha", "value": "60"}],
                "statistics": {
                    "team": "Команда 4",
                    "battle_statistics": {"wins": 5, "losses": 0, "draws": None},
                    "mission_statistics": [{"rank": "D", "successes": 4, "failures": 0}],
                },
            },
        )
        for value in (
            "Конохагакуре: 60",
            "Команда: Команда 4",
            "победы — 5",
            "поражения — 0",
            "D: выполнено 4 | провалено 0",
        ):
            self.assertIn(value, text)
        self.assertNotIn("8 ступень", text)
        self.assertIn("Команда: не указана", render_dossier_category("statistics", {}))

    def test_unknown_category_is_rejected(self):
        with self.assertRaises(ValueError):
            render_dossier_category("raw_json", {})

    def test_current_teams_keep_all_memberships_visible(self):
        text = render_dossier_category(
            "statistics", {"statistics": {"teams": [{"name": "Команда 4", "role": "Капитан"}, {"name": "Разведка"}]}}
        )
        self.assertIn("Команда 4 (Капитан), Разведка", text)
        self.assertNotIn("Команда: не указана", text)
