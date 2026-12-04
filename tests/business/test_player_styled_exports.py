"""Check the files the cabinet downloads and sends for the published design."""

from io import BytesIO
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from docx import Document
from docx.oxml.ns import qn
from fastapi import HTTPException
from PIL import Image
from pypdf import PdfReader

from sw_bot.application.ports.exports import ExportedDossier
from sw_bot.interfaces.http import player_dossier
from sw_bot.interfaces.http.dossier_editor_schema import Design
from sw_bot.modules.characters.queries import DossierView
from sw_bot.shared.errors.common import AccessDeniedError


class PlayerStyledExportTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.design = Design.model_validate(
            {
                "title": "Полевой архив",
                "subtitle": "Особый выпуск",
                "quote": "Держать строй",
                "paper": "#18232b",
                "ink": "#ffffff",
                "accent": "#fba32e",
                "frame": "double",
                "typeface": "serif",
                "spacing": "wide",
                "portrait": "41",
                "cover_fields": ["age"],
                "blocks": [
                    {"kind": "text", "title": "Первая запись", "body": "Боевой журнал"},
                    {"kind": "section", "section": "overview", "visible": False},
                    {"kind": "section", "section": "stats", "title": "Подготовка"},
                    {"kind": "image", "title": "Схема", "image": "42"},
                    {"kind": "image", "title": "Чужое фото", "image": "43"},
                    {"kind": "image", "image": "44", "visible": False},
                ],
            }
        )
        self.appearance = AsyncMock(
            return_value={"designs": [self.design.model_dump(), Design(title="Другой вариант").model_dump()]}
        )
        self.current = SimpleNamespace(character_id=7)
        self.queries = SimpleNamespace(
            get_current=AsyncMock(return_value=self.current),
            get_dossier=AsyncMock(
                return_value=DossierView(
                    7,
                    "Акира",
                    1,
                    "active",
                    1,
                    {
                        "profile": {"name": "Акира", "age": 18, "biography": "Скрытый раздел"},
                        "stats": [{"name": "Скорость", "base_value": 4}],
                    },
                )
            ),
        )
        png = BytesIO()
        Image.new("RGB", (40, 60), "#35756b").save(png, "PNG")
        self.attachments = SimpleNamespace(
            get=AsyncMock(side_effect=self.image),
            download=AsyncMock(return_value=SimpleNamespace(content=png.getvalue())),
            list_for_target=AsyncMock(return_value=SimpleNamespace(main_attachment_id=41)),
        )
        self.standard_export = AsyncMock(return_value=ExportedDossier(b"standard", "Досье Акира.txt", "text/plain"))
        self.services = SimpleNamespace(
            shinobipass=SimpleNamespace(appearance=SimpleNamespace(editor=self.appearance)),
            attachments=self.attachments,
            character_queries=self.queries,
            dossier_exports=SimpleNamespace(export=self.standard_export),
        )
        self.request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(services=self.services)))
        )

    async def image(self, *, telegram_id, attachment_id):
        self.assertEqual(telegram_id, 91)
        return SimpleNamespace(target_kind="character", target_id=8 if attachment_id == 43 else 7, is_image=True)

    async def test_pdf_download_uses_saved_cover_color_and_visible_blocks(self):
        response = await player_dossier.export_dossier(self.request, "pdf", 91)
        pdf = PdfReader(BytesIO(response.body))
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.assertIn(b".094118 .137255 .168627 rg", pdf.pages[0].get_contents().get_data())
        self.assertTrue(pdf.pages[0].images)
        self.assertIn("Полевой архив", pdf.pages[0].extract_text())
        text = " ".join(page.extract_text() for page in pdf.pages[2:])
        self.assertLess(text.index("Боевой журнал"), text.index("Подготовка"))
        self.assertIn("Изображение недоступно", text)
        self.assertNotIn("Скрытый раздел", text)
        self.assertEqual([call.kwargs["attachment_id"] for call in self.attachments.download.await_args_list], [41, 42])
        self.standard_export.assert_not_awaited()

    async def test_word_delivery_sends_editable_text_and_styled_pages_to_verified_user(self):
        with patch.object(player_dossier, "deliver_dossier_document", new_callable=AsyncMock) as deliver:
            response = await player_dossier.send_dossier(self.request, "docx", 91)
        self.assertEqual(response.status_code, 204)
        recipient, content, filename = deliver.await_args.args
        self.assertEqual((recipient, filename), (91, "Досье Акира.docx"))
        word = Document(BytesIO(content))
        paragraphs = [paragraph.text for paragraph in word.paragraphs]
        self.assertIn("Полевой архив", paragraphs)
        self.assertIn("Особый выпуск", paragraphs)
        self.assertIn("«Держать строй»", paragraphs)
        self.assertIn("Возраст · 18", paragraphs)
        self.assertLess(paragraphs.index("Боевой журнал"), paragraphs.index("Подготовка"))
        self.assertNotIn("Скрытый раздел", " ".join(paragraphs))
        self.assertEqual(len(word.inline_shapes), 2)
        self.assertEqual(str(word.styles["Normal"].font.color.rgb), "FFFFFF")
        self.assertEqual(word.element.find(qn("w:background")).get(qn("w:color")), "18232B")
        borders = word.sections[0]._sectPr.find(qn("w:pgBorders"))
        self.assertEqual(borders.find(qn("w:top")).get(qn("w:val")), "double")

    async def test_reset_design_uses_default_cabinet_and_gallery_portrait(self):
        self.appearance.return_value["use_default"] = True
        response = await player_dossier.export_dossier(self.request, "pdf", 91)
        cover = PdfReader(BytesIO(response.body)).pages[0]
        self.assertIn(b".105882 .113725 .14902 rg", cover.get_contents().get_data())
        self.assertIn("Акира", cover.extract_text())
        self.assertNotIn("Полевой архив", cover.extract_text())
        self.assertTrue(cover.images)

    async def test_txt_keeps_the_standard_renderer_without_reading_appearance(self):
        response = await player_dossier.export_dossier(self.request, "txt", 91)
        self.assertEqual(response.body, b"standard")
        self.standard_export.assert_awaited_once_with(telegram_id=91, character_id=7, format="txt")
        self.appearance.assert_not_awaited()

    async def test_styled_export_rechecks_authorization_before_delivering(self):
        dossier = self.queries.get_dossier.return_value
        self.queries.get_dossier.side_effect = (dossier, AccessDeniedError(7, "character"))
        with patch.object(player_dossier, "deliver_dossier_document", new_callable=AsyncMock) as deliver:
            with self.assertRaises(HTTPException) as failure:
                await player_dossier.send_dossier(self.request, "pdf", 91)
        self.assertEqual(failure.exception.status_code, 404)
        deliver.assert_not_awaited()

    async def test_styled_export_rejects_a_variant_unpublished_during_generation(self):
        self.appearance.side_effect = (self.appearance.return_value, {"use_default": True})
        with self.assertRaises(HTTPException) as failure:
            await player_dossier.export_dossier(self.request, "pdf", 91)
        self.assertEqual(failure.exception.status_code, 409)

    async def test_styled_export_retains_the_document_size_limit(self):
        with patch.object(player_dossier, "MAX_DOCUMENT_BYTES", 10):
            with self.assertRaises(HTTPException) as failure:
                await player_dossier.export_dossier(self.request, "pdf", 91)
        self.assertEqual(failure.exception.status_code, 422)
