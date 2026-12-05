"""Keep social cards faithful to source rules without repeating their headings."""

import unittest
from pathlib import Path

from aiogram.utils.text_decorations import html_decoration

from sw_bot.interfaces.telegram.social_technique_display import render_social_technique
from sw_bot.interfaces.telegram.style import formatted_parts
from sw_bot.modules.catalogs.social_source_bundle import load_social_source_bundle

SOURCE_MANIFEST = Path(__file__).resolve().parents[2] / "data/catalogs/sources/manifest.json"


class SocialTechniqueDisplayTests(unittest.TestCase):
    @unittest.skipUnless(SOURCE_MANIFEST.is_file(), "requires local catalog source files")
    def test_verified_source_keeps_heading_and_inline_bold(self):
        entry = next(entry for entry in load_social_source_bundle()["entries"] if entry["name"] == "Подготовка")
        rendered = render_social_technique({"name": entry["name"], **entry["fields"]}, title="• Подготовка")
        self.assertTrue(hasattr(rendered, "bold_spans"))
        part = formatted_parts(rendered)[0]
        html = html_decoration.unparse(part["text"], part["entities"])
        self.assertIn("<b>две техники сразу</b>", html)
        self.assertIn("<b>одну технику, требующую подготовки</b>", html)
        self.assertIn("<b>Подготовка — (Защитная)</b>", html)

    @unittest.skipUnless(SOURCE_MANIFEST.is_file(), "requires local catalog source files")
    def test_examples_bold_only_the_source_heading(self):
        entry = next(entry for entry in load_social_source_bundle()["entries"] if entry["name"] == "Взять на слабо")
        rendered = render_social_technique({"name": entry["name"], **entry["fields"]}, title="• Взять на слабо")
        part = formatted_parts(rendered)[0]
        html = html_decoration.unparse(part["text"], part["entities"])
        self.assertIn("<b>Примеры условий для техники «Взять на слабо»:</b>", html)
        self.assertIn("<blockquote>", html)
        self.assertIn("• Не использовать СД", html)
        self.assertNotIn("<b>Не использовать СД</b>", html)

    def test_custom_phrase_does_not_gain_source_markup(self):
        rendered = render_social_technique(
            {"name": "Подготовка", "description": "две техники сразу <b>не разметка</b>"}, title="• Подготовка"
        )
        self.assertFalse(hasattr(rendered, "bold_spans"))
        part = formatted_parts(rendered)[0]
        html = html_decoration.unparse(part["text"], part["entities"])
        self.assertIn("Две техники сразу &lt;b&gt;не разметка&lt;/b&gt;", html)
        self.assertNotIn("<b>две техники сразу</b>", html)

    def test_complete_source_keeps_mechanics_but_has_one_title(self):
        source = (
            "Красноречие — (Атакующая)\n"
            "Подготовка: Нет\nОА: Харизма\n"
            "Эффект: Урон рассчитывается как при обычном «Убеждении». "
            "При успешном пробитии добавляет +10 к текущей Харизме "
            "(максимум — не более, чем ваш изначальный показатель Харизмы + 10).\n"
            "Ограничения: лимит суммарной харизмы указан выше."
        )
        rendered = render_social_technique({"name": "Красноречие", "description": source}, title="• Красноречие")
        self.assertEqual(rendered, "• " + source)
        self.assertEqual(rendered.count("Красноречие"), 1)
        for unrelated in ("Ранг:", "Контроль чакры:", "Скорость:", "Затраты чакры:"):
            self.assertNotIn(unrelated, rendered)

    def test_catalog_text_wins_over_an_abbreviated_import(self):
        source = "Лесть — (Защитная)\nПодготовка: Нет\nОЗ: Харизма\nЭффект: Полное правило.\nОграничения: Нет."
        rendered = render_social_technique(
            {"name": "ЛЕСТЬ", "description": "Сокращение.", "catalog_entry": {"name": "Лесть", "description": source}},
            title="• Лесть",
        )
        self.assertEqual(rendered, "• " + source)

    def test_free_description_changes_only_its_initial_letter(self):
        rendered = render_social_technique(
            {"name": "Особая", "description": "  «мЯгкий <текст>»\n\n• условие с ОА/ОЗ и +10."},
            title="• Особая",
        )
        self.assertEqual(rendered, "• Особая\n«МЯгкий <текст>»\n\n• условие с ОА/ОЗ и +10.")

    def test_source_examples_and_paragraphs_are_unchanged(self):
        body = (
            "Взять на слабо — (Атакующая)\nПодготовка: Нет\nОА: любой стат\n"
            "Эффект: При успехе выполнить условие или потерять 10 + 1/10 репутации.\n"
            "Ограничения: После успеха нельзя повторить.\n\n"
            "Примеры условий для техники «Взять на слабо»:\n"
            "• Не использовать СД\n• Не раскрывать ваше СД\n• и т. п."
        )
        self.assertEqual(
            render_social_technique({"name": "Взять на слабо", "description": body}, title="• Взять на слабо"),
            "• " + body,
        )

    def test_an_unrelated_first_line_is_not_removed(self):
        self.assertEqual(
            render_social_technique(
                {"name": "Лесть", "description": "Убеждение — важная часть истории.\nСохранить объяснение."},
                title="• Лесть",
            ),
            "• Лесть\nУбеждение — важная часть истории.\nСохранить объяснение.",
        )

    def test_missing_description_does_not_invent_fields(self):
        self.assertEqual(render_social_technique({"name": "Лесть"}, title="• Лесть"), "• Лесть")
