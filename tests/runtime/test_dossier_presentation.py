"""Verify that Telegram spoilers cover game data and only the active character is affected."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.interfaces.telegram.dossier_pages import dossier_page
from sw_bot.interfaces.telegram.dossier_view import render_dossier_category
from sw_bot.interfaces.telegram.style import formatted_parts
from sw_bot.modules.characters.presentation import presentation_for_current


class DossierPresentationTests(unittest.TestCase):
    def test_overview_keeps_identity_visible_and_places_game_data_in_one_spoiler(self):
        sections = {
            "profile": {
                "name": "Куби 🦊",
                "rank": "Генин",
                "clan": "Номи",
                "questionnaire_url": "https://example.test/profile",
                "notes": "Заметка",
            },
            "development": {"classes": [{"name": "Сенсор"}], "elements": [{"name": "Дотон"}]},
        }
        rendered = render_dossier_category("overview", sections, presentation=True)
        page, _ = dossier_page(rendered, context="Досье", page=0, callback="sw:sec:7:overview")
        (part,) = formatted_parts(page)
        (entity,) = [item for item in part["entities"] if item.type == "spoiler"]
        encoded = part["text"].encode("utf-16-le")
        visible = encoded[: entity.offset * 2].decode("utf-16-le")
        hidden = encoded[entity.offset * 2 : (entity.offset + entity.length) * 2].decode("utf-16-le")
        for value in ("Куби 🦊", "Генин", "https://example.test/profile"):
            self.assertIn(value, visible)
        for value in ("Номи", "Заметка", "Сенсор", "Дотон"):
            self.assertIn(value, hidden)

    def test_long_technique_keeps_spoiler_after_pagination(self):
        rendered = render_dossier_category(
            "social", {"techniques": {"social": [{"name": "Техника", "description": "Секрет 🦊 " * 650}]}}
        )
        for page_number in (0, 1):
            page, _ = dossier_page(
                rendered, context="Досье", page=page_number, callback="sw:sec:7:social", spoiler=True
            )
            for part in formatted_parts(page):
                self.assertTrue(any(entity.type == "spoiler" for entity in part["entities"]))


class PresentationOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_mode_applies_only_to_the_viewers_current_character(self):
        services = SimpleNamespace(
            identity=SimpleNamespace(get_presentation_mode=AsyncMock(return_value=True)),
            character_queries=SimpleNamespace(get_current=AsyncMock(return_value=SimpleNamespace(character_id=7))),
        )
        self.assertTrue(await presentation_for_current(services, 91, 7))
        self.assertFalse(await presentation_for_current(services, 91, 8))


if __name__ == "__main__":
    unittest.main()
