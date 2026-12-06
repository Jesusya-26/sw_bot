"""Verify ranked catalog suggestions without name-based automatic substitutions."""

import unittest

from sw_bot.modules.catalogs.name_search import rank_names


class CatalogNameSearchTests(unittest.TestCase):
    def test_supports_typos_word_order_keyboard_layout_and_abbreviations(self):
        rows = [{"name": name} for name in ("Боевой кунай", "Метательный кунай", "Теневое клонирование")]
        for query, expected in (
            ("кунай метательный", "Метательный кунай"),
            ("метатльный кунай", "Метательный кунай"),
            ("vtnfntkmysq reyfq", "Метательный кунай"),
            ("тк", "Теневое клонирование"),
        ):
            with self.subTest(query=query):
                self.assertEqual(rank_names(rows, query)[0]["name"], expected)

    def test_preserves_qualifiers_and_does_not_return_unrelated_products(self):
        rows = [{"name": "Кунай"}, {"name": "Кунай с ядом"}, {"name": "Боевой кунай"}]
        self.assertEqual(rank_names(rows, "кунай")[0], rows[0])
        self.assertEqual(rank_names(rows, "кунай яд")[0], rows[1])
        self.assertEqual(rank_names(rows, "кунай огненный"), [])

    def test_combat_rank_qualifier_filters_results(self):
        rows = [{"name": "Сердце гроз", "rank": rank} for rank in ("B", "C")]
        self.assertEqual(rank_names(rows, "серце гроз [С]"), [rows[1]])
