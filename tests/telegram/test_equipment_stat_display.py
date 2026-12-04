"""Equipment effects remain visible alongside the temporary stat component."""

import unittest

from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.style import formatted_parts


class EquipmentStatDisplayTests(unittest.TestCase):
    def render(self, **changes):
        stat = {
            "name": "Ловкость",
            "code": "agility",
            "kind": "talent",
            "base_value": 60,
            "bonus_value": 1,
            "stored_temporary_value": 2,
            "temporary_value": -3,
            "equipment_temporary_value": -5,
            "equipment_sources": [{"name": "Тяжёлый доспех", "value": -5}],
        }
        stat.update(changes)
        return render_dossier_category("stats", {"stats": [stat]})

    def test_equipment_source_explains_the_combined_temporary_bonus(self):
        text = self.render()
        self.assertIn("временно −3", text)
        self.assertIn("= 58", text)
        self.assertIn("\n  ↳ Тяжёлый доспех (−5)", text)
        self.assertNotIn("Экипировка:", text)

    def test_offsetting_items_still_show_their_temporary_contributions(self):
        text = self.render(
            temporary_value=0,
            stored_temporary_value=0,
            equipment_temporary_value=0,
            equipment_sources=[{"name": "Тяжёлый доспех", "value": -5}, {"name": "Спортивный костюм", "value": 5}],
        )
        self.assertIn("временно 0", text)
        self.assertIn("\n  ↳ Спортивный костюм (+5)", text)
        self.assertIn("\n  ↳ Тяжёлый доспех (−5)", text)

    def test_unknown_stored_temporary_value_does_not_hide_known_equipment_effect(self):
        text = self.render(temporary_value=None, stored_temporary_value=None)
        self.assertIn("• Ловкость: 60 (+1; снаряжение −5)", text)
        self.assertIn("\n  ↳ Тяжёлый доспех (−5)", text)
        self.assertNotIn("временно не указано", text)
        self.assertNotIn(" = ", text)

    def test_unknown_stored_temporary_shows_numeric_gear_without_inventing_total(self):
        text = self.render(
            bonus_value=0,
            temporary_value=None,
            stored_temporary_value=None,
            equipment_sources=[{"name": "Тяжёлый доспех из ЧП стали", "value": -5}],
        )
        self.assertIn("• Ловкость: 60 (снаряжение −5)\n  ↳ Тяжёлый доспех из ЧП стали (−5)", text)
        self.assertNotIn("55", text)
        self.assertNotIn("временно не указано", text)

    def test_unknown_base_and_permanent_bonus_stay_unknown_with_visible_gear(self):
        text = self.render(base_value=None, bonus_value=None, temporary_value=None, stored_temporary_value=None)
        self.assertIn("• Ловкость: не указано (снаряжение −5)", text)
        self.assertNotIn(" = ", text)

    def test_unknown_stored_temporary_shows_zero_net_gear_and_both_sources(self):
        text = self.render(
            temporary_value=None,
            stored_temporary_value=None,
            equipment_temporary_value=0,
            equipment_sources=[{"name": "Тяжёлый доспех", "value": -5}, {"name": "Спортивный костюм", "value": 5}],
        )
        self.assertIn("снаряжение 0", text)
        self.assertIn("\n  ↳ Тяжёлый доспех (−5)\n  ↳ Спортивный костюм (+5)", text)
        self.assertNotIn(" = ", text)

    def test_dynamic_carried_heading_keeps_only_its_label_emphasized(self):
        text = "Инвентарь\n\nС собой (99/100):\n• Кунай ×1 (1)"
        part = formatted_parts(text)[0]
        encoded = text.encode("utf-16-le")
        bold = [
            encoded[e.offset * 2 : (e.offset + e.length) * 2].decode("utf-16-le")
            for e in part["entities"]
            if e.type == "bold"
        ]
        self.assertIn("С собой (99/100):", bold)
        self.assertNotIn("• Кунай ×1 (1)", bold)
