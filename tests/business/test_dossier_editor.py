"""Test the Mini App's trust boundary and user-defined print layout."""

import hashlib
import hmac
import json
from io import BytesIO
from unittest import TestCase
from urllib.parse import urlencode

from pydantic import ValidationError
from pypdf import PdfReader

from sw_bot.interfaces.documents.styled_dossier import render_styled_dossier
from sw_bot.interfaces.http.dossier_editor_schema import Design, default_design
from sw_bot.interfaces.http.telegram_launch import verified_telegram_id
from sw_bot.interfaces.http.web_session import SESSION_AGE, issue_session, session_identity


class DossierEditorTests(TestCase):
    def test_session_outlives_launch_data_and_cannot_change_identity(self):
        token = issue_session(42, "web-secret", now=1000)
        self.assertEqual(session_identity(token, "web-secret", now=2000), 42)
        for candidate, secret, now in (
            (token.replace("42.", "41.", 1), "web-secret", 2000),
            (token, "another-secret", 2000),
            (token, "web-secret", 1000 + SESSION_AGE),
        ):
            with self.assertRaises(ValueError):
                session_identity(candidate, secret, now=now)

    def test_telegram_launch_must_be_signed_and_fresh(self):
        fields = {"auth_date": "1000", "user": json.dumps({"id": 123}), "query_id": "opaque"}
        key = hmac.digest(b"WebAppData", b"test-token", "sha256")
        data = "\n".join(f"{name}={value}" for name, value in sorted(fields.items()))
        signed = urlencode({**fields, "hash": hmac.new(key, data.encode(), hashlib.sha256).hexdigest()})
        self.assertEqual(verified_telegram_id(signed, "test-token", now=1050), 123)
        for invalid, now in ((signed, 2000), (signed + "&auth_date=1030", 1050), (signed.replace("123", "999"), 1050)):
            with self.assertRaises(ValueError):
                verified_telegram_id(invalid, "test-token", now=now)

    def test_old_settings_are_carried_into_first_design(self):
        design = default_design({"theme": "scroll", "title": "Личное дело", "tagline": "Моя цитата"})
        self.assertEqual(design.title, "Личное дело")
        self.assertEqual(design.quote, "Моя цитата")
        self.assertEqual(design.preset, "scroll")

    def test_layout_rejects_duplicate_sections_and_untrusted_gallery_urls(self):
        design = default_design({}).model_dump()
        with self.assertRaises(ValidationError):
            Design.model_validate({**design, "blocks": design["blocks"] + [design["blocks"][0]]})
        with self.assertRaises(ValidationError):
            Design.model_validate({**design, "portrait": "https://example.com/img.png"})

    def test_styled_export_preserves_section_order_and_long_custom_text(self):
        design = Design.model_validate(
            {
                "title": "Архив полевой разведки",
                "typeface": "serif",
                "blocks": [
                    {"kind": "section", "section": "stats", "title": "Подготовка"},
                    {"kind": "text", "title": "Дневник", "body": "Ночная дорога.\n" * 120},
                    {"kind": "section", "section": "overview", "visible": False},
                ],
            }
        )
        pdf = PdfReader(
            BytesIO(
                render_styled_dossier(
                    design,
                    "Акира",
                    {"stats": {"lines": ["Скорость — 40"]}, "overview": {"lines": ["Скрытый раздел"]}},
                    {},
                    {},
                )
            )
        )
        body = " ".join(" ".join(page.extract_text().split()) for page in pdf.pages)
        self.assertGreaterEqual(len(pdf.pages), 3)
        self.assertIn("Архив полевой разведки", body)
        self.assertIn("Скорость", body)
        self.assertNotIn("Скрытый раздел", body)
        self.assertEqual(body.count("Ночная дорога."), 120)
