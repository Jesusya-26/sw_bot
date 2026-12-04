"""Verify that cabinet downloads use the saved design and preserve standard TXT."""

import unittest
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from PIL import Image
from pypdf import PdfReader

from sw_bot.interfaces.http.dossier_editor_schema import Block, Design
from tests.runtime import test_dossier_workspace as workspace


class StyledDossierExportTests(unittest.IsolatedAsyncioTestCase):
    setUp = workspace.DossierWorkspaceTests.setUp
    request = workspace.DossierWorkspaceTests.request

    async def test_visual_exports_use_the_published_cover_order_and_colors(self):
        portrait = BytesIO()
        Image.new("RGB", (140, 180), "#723747").save(portrait, format="PNG")
        item = await self.services.attachments.upload(
            telegram_id=801,
            target_kind="character",
            target_id=41,
            content=portrait.getvalue(),
            filename="Портрет.png",
            submission_key="styled-export-cover",
        )
        design = Design(
            title="Архив разведчика",
            paper="#2d191d",
            ink="#f8e9de",
            accent="#ef857c",
            frame="double",
            portrait=str(item.attachment_id),
            typeface="serif",
            crop_x=40,
            blocks=[
                Block(kind="text", title="Полевые записи", body="Текст первой страницы"),
                Block(kind="section", section="stats", title="Практика"),
                Block(kind="section", section="combat", title="Скрытый раздел", visible=False),
            ],
        )
        await self.services.shinobipass.appearance.save_designs(
            telegram_id=801,
            character_id=41,
            revision=0,
            designs=[design.model_dump(mode="json")],
        )
        url = "/app/player/dossier/export/"
        pdf = PdfReader(BytesIO(await self.request(url + "pdf")))
        self.assertIn("Архив разведчика", pdf.pages[0].extract_text())
        self.assertIn("/XObject", pdf.pages[0]["/Resources"])
        text = "\n".join(page.extract_text() for page in pdf.pages)
        self.assertLess(text.index("Полевые записи"), text.index("Практика"))
        self.assertNotIn("Скрытый раздел", text)

        word = Document(BytesIO(await self.request(url + "docx")))
        (background,) = word.element.xpath("./w:background")
        self.assertEqual("2D191D", background.get(qn("w:color")))
        (border,) = word.sections[0]._sectPr.xpath("./w:pgBorders/w:top")
        self.assertEqual("double", border.get(qn("w:val")))
        self.assertEqual("EF857C", border.get(qn("w:color")))
        self.assertEqual("F8E9DE", str(word.styles["Normal"].font.color.rgb))
        self.assertEqual(1, len(word.inline_shapes))
        (picture,) = (paragraph for paragraph in word.paragraphs if paragraph._p.xpath("./w:r/w:drawing"))
        self.assertEqual(1.0, picture.paragraph_format.line_spacing)
        self.assertEqual(
            ["Полевые записи", "Практика"], [p.text for p in word.paragraphs if p.style.name == "Heading 1"]
        )
        self.assertEqual("Архив разведчика", word.core_properties.title)

        txt = (await self.request(url + "txt")).decode("utf-8")
        self.assertIn("📋 Боевые техники", txt)
        self.assertNotIn("Архив разведчика", txt)
