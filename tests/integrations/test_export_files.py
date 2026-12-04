"""Generated dossier formats retain literal content, Cyrillic and all seven sections."""

import unittest
from dataclasses import replace
from io import BytesIO

from docx import Document
from pypdf import PdfReader

from sw_bot.interfaces.documents.dossier import DossierExportRenderer
from sw_bot.modules.characters.queries import DossierView


class DossierFileTests(unittest.TestCase):
    def setUp(self):
        self.renderer = DossierExportRenderer()
        self.dossier = DossierView(
            7,
            "Куби Номи",
            1,
            "active",
            1,
            {
                "profile": {
                    "name": "КУБИ НОМИ",
                    "village": "Коноха",
                    "questionnaire_url": "https://example.org/anketa",
                    "origin_post_urls": ["https://example.org/origin"],
                    "notes": "Заметка <>& героя.",
                },
                "wallet": {"balance_ryo": 5},
                "inventory": [],
                "features": [{"name": "Дар", "feature_type": "unique_talent", "description": "Особое правило."}],
                "techniques": {
                    "combat": [
                        {"name": "Луч", "rank": "B", "technique_type": "attack", "description": "Прямой луч <>&."}
                    ],
                    "social": [],
                },
                "stats": [],
                "statistics": {},
                "development": {},
            },
        )

    def test_txt_is_utf8_and_includes_literal_complete_sections(self):
        text = self.renderer.render(self.dossier, "txt").decode("utf-8")
        self.assertIn("Куби Номи", text)
        self.assertIn("Заметка <>& героя.", text)
        self.assertIn("https://example.org/anketa", text)
        self.assertIn("https://example.org/origin", text)
        self.assertIn("Прямой луч <>&.", text)
        for title in (
            "Основная информация",
            "Кошелёк и инвентарь",
            "Боевые техники",
            "Социальные техники",
            "Статы",
            "Статистика",
            "Особенности",
        ):
            self.assertIn(title, text)

    def test_docx_opens_and_preserves_russian_and_literal_xml_characters(self):
        document = Document(BytesIO(self.renderer.render(self.dossier, "docx")))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs)
        self.assertIn("Заметка <>& героя.", text)
        self.assertIn("https://example.org/anketa", text)
        self.assertIn("https://example.org/origin", text)
        self.assertIn("Особое правило.", text)
        self.assertEqual(document.paragraphs[0].style.name, "Title")

    def test_pdf_has_extractable_cyrillic_and_safe_literal_characters(self):
        reader = PdfReader(BytesIO(self.renderer.render(self.dossier, "pdf")))
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Куби Номи", text)
        self.assertIn("Заметка <>& героя.", text)
        self.assertIn("https://example.org/anketa", text)
        self.assertIn("https://example.org/origin", text)
        self.assertIn("Прямой луч <>&.", text)
        self.assertIn("Особенности", text)

    def test_pdf_fitting_technique_cards_do_not_leave_their_description_on_another_page(self):
        sections = dict(self.dossier.sections)
        sections["techniques"] = {
            "combat": [
                {
                    "name": f"Уникальная карта {number}",
                    "rank": "B",
                    "technique_type": "attack",
                    "description": ("Полное подробное правило. " * 100) + f" Завершение {number}.",
                }
                for number in range(1, 4)
            ],
            "social": [],
        }
        dossier = replace(self.dossier, sections=sections)
        reader = PdfReader(BytesIO(self.renderer.render(dossier, "pdf")))
        texts = [page.extract_text() for page in reader.pages]
        for number in range(1, 4):
            containing = [text for text in texts if f"Уникальная карта {number}" in text]
            self.assertEqual(len(containing), 1)
            self.assertIn(f"Завершение {number}.", containing[0])
