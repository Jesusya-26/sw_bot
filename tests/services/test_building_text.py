"""Separate marked mechanics without losing the surrounding NPC biographies."""

import unittest


class BuildingTextTests(unittest.TestCase):
    def test_effect_and_npc_biography_are_separate(self):
        from sw_bot.modules.villages.building_text import split_building_text

        lore, effect = split_building_text(
            "Название\n\nЛор здания.\n\nЭФФЕКТ\n\n+3 ловкости за пост.\n\nПлата: 50 рё.\n\n[NPC] Нори\n\nБиография Нори."
        )
        self.assertIn("Биография Нори.", lore)
        self.assertNotIn("+3 ловкости", lore)
        self.assertEqual(effect, "+3 ловкости за пост.\n\nПлата: 50 рё.")

    def test_unmarked_text_stays_lore_and_unknown_effect_stays_unknown(self):
        from sw_bot.modules.villages.building_text import split_building_text

        self.assertEqual(split_building_text("Лор без правил."), ("Лор без правил.", None))

    def test_emoji_does_not_hide_a_bonus_heading(self):
        from sw_bot.modules.villages.building_text import split_building_text

        lore, effect = split_building_text("Горячие источники\n\nЛор.\n\n🇯🇵 Бонус: +3 чакры.\n\n🇯🇵 Плата: 50 рё.")
        self.assertIn("Лор.", lore)
        self.assertIn("+3 чакры", effect)
        self.assertIn("50 рё", effect)
