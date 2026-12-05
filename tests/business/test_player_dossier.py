"""Exercise the player dossier and file adapter's ownership and request boundaries."""

from decimal import Decimal
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from fastapi import HTTPException, Response
from starlette.requests import Request

from sw_bot.interfaces.http import player_dossier, web_http
from sw_bot.interfaces.http.player_dossier_content import dossier_sections


class PlayerDossierTests(IsolatedAsyncioTestCase):
    """Build the HTTP context with owned and staff-visible data kept distinct."""

    def setUp(self):
        self.queries = SimpleNamespace(get_current=AsyncMock(return_value=SimpleNamespace(character_id=31)))
        self.attachments = SimpleNamespace(
            get=AsyncMock(), download=AsyncMock(), list_for_target=AsyncMock(), upload=AsyncMock()
        )
        self.runtime = SimpleNamespace(
            services=SimpleNamespace(
                character_queries=self.queries,
                identity=SimpleNamespace(get_presentation_mode=AsyncMock(return_value=False)),
                attachments=self.attachments,
                character_models=SimpleNamespace(player_model=AsyncMock(return_value=None)),
                shinobipass=SimpleNamespace(appearance=SimpleNamespace(editor=AsyncMock(return_value={}))),
            )
        )
        self.app = SimpleNamespace(state=SimpleNamespace(runtime=self.runtime))

    def request(self, *chunks):
        """Create a streamed request for the real Starlette body iterator."""
        pending = iter(chunks)

        async def receive():
            body = next(pending, None)
            return {"type": "http.request", "body": body or b"", "more_body": body is not None}

        return Request({"type": "http", "headers": [], "app": self.app}, receive)

    def test_technique_control_only_shows_a_name_even_with_legacy_numbers(self):
        techniques = {
            "combat": [
                {"name": "Пустота", "description": "Привязан к контролю Ян.", "chakra_control_required": 1},
                {"name": "Другая", "chakra_control_stat_id": 777, "chakra_control_required": 4},
                {
                    "name": "Щит",
                    "chakra_control_stat_id": 8,
                    "chakra_control_name": "Инь",
                    "chakra_control_required": 2,
                },
            ]
        }
        section = next(row for row in dossier_sections({"techniques": techniques}) if row["key"] == "combat")
        controls = {
            group["title"]: [entry["value"] for entry in group["entries"] if "контроль" in entry["label"].casefold()]
            for group in section["groups"]
        }
        self.assertEqual({"Пустота": ["Ян"], "Другая": [], "Щит": ["Инь"]}, controls)

    def test_dossier_projects_current_totals_and_nested_inventory(self):
        sections = {
            "stats": [
                {
                    "name": "Ловкость",
                    "kind": "talent",
                    "base_value": 60,
                    "bonus_value": 0,
                    "stored_temporary_value": 0,
                    "temporary_value": -5,
                    "total_value": 55,
                    "equipment_sources": [{"name": "Тяжёлый доспех", "value": Decimal("-5")}],
                }
            ],
            "inventory": [
                {"inventory_item_id": 1, "name": "Кунай", "location": "carried", "quantity": 2, "weight": 1},
                {
                    "inventory_item_id": 2,
                    "name": "Кунай",
                    "location": "carried",
                    "quantity": 1,
                    "weight": 1,
                    "modifications": [{"name": "Яд", "properties": {"poison_name": "Снотворное"}}],
                },
                {"inventory_item_id": 3, "name": "Макибиши", "parent_item_id": 2, "quantity": 1, "weight": 1},
                {"inventory_item_id": 4, "name": "Макибиши", "parent_item_id": 2, "quantity": 1, "weight": 1},
            ],
        }
        payload = {section["key"]: section["groups"] for section in dossier_sections(sections)}
        stat = payload["stats"][0]
        self.assertEqual(("talent", "55"), (stat["category"], stat["summary"]))
        self.assertIn({"label": "Тяжёлый доспех", "value": "-5"}, stat["entries"])
        load, ordinary, modified = payload["equipment"]
        self.assertEqual(("carried_load", "3/100"), (load["category"], load["summary"]))
        self.assertEqual([], ordinary["modifiers"])
        self.assertEqual(["Снотворное"], modified["modifiers"])
        self.assertEqual([("Макибиши", "2")], [(row["title"], row["summary"]) for row in modified["children"]])

    def test_dossier_lists_learned_techniques_and_reads_stored_mission_counters(self):
        sections = dossier_sections(
            {
                "techniques": {
                    "combat": [{"name": "Освоенная", "status": "known"}, {"name": "В процессе", "status": "learning"}],
                    "social": [{"name": "Переговоры", "status": None}, {"name": "Запечатанная", "status": "sealed"}],
                },
                "statistics": {"missions": [{"mission_rank": "C", "success_count": 2, "failure_count": 0}]},
            }
        )
        groups = {section["key"]: section["groups"] for section in sections}
        for category, name in (("combat", "Освоенная"), ("social", "Переговоры")):
            self.assertEqual([name], [row["title"] for row in groups[category]])
            self.assertNotIn("Освоение", [entry["label"] for entry in groups[category][0]["entries"]])
        mission = next(row for row in groups["statistics"] if row["category"] == "missions")
        self.assertEqual("C", mission["title"])
        self.assertEqual(["2", "0"], [entry["value"] for entry in mission["entries"]])

    def test_stats_use_base_and_equipment_when_optional_values_are_missing(self):
        section = {
            "stats": [
                {
                    "name": "Ловкость",
                    "base_value": Decimal("60"),
                    "bonus_value": None,
                    "temporary_value": None,
                    "equipment_temporary_value": Decimal("-5"),
                },
                {"name": "Интеллект", "base_value": Decimal("0"), "temporary_value": None},
                {"name": "Стойкость", "base_value": None, "bonus_value": Decimal("5")},
            ]
        }
        groups = next(row["groups"] for row in dossier_sections(section) if row["key"] == "stats")
        self.assertEqual(["55", "0", ""], [group["summary"] for group in groups])

    async def test_player_without_active_character_has_an_empty_state(self):
        self.queries.get_current.return_value = None
        response = Response()
        self.assertEqual(await player_dossier.get_dossier(self.request(), 51, response), {"character": None})
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        self.attachments.list_for_target.assert_not_awaited()

    async def test_dossier_projects_allowed_fields_and_string_identifiers(self):
        self.queries.get_dossier = AsyncMock(
            return_value=SimpleNamespace(
                character_id=31,
                name="Игрок",
                status="active",
                profile_version=7,
                sections={
                    "profile": {"name": "Игрок", "height_cm": Decimal("171.25"), "village_id": 14},
                    "techniques": {"social": [{"name": "Переговоры", "status": "known", "description": "Свой текст"}]},
                    "stats": [{"name": "Чакра", "base_value": Decimal("20.0"), "stat_type_id": 88}],
                },
            )
        )
        self.attachments.list_for_target.return_value = SimpleNamespace(main_attachment_id=11)
        result = await player_dossier.get_dossier(self.request(), 51, Response())
        character = result["character"]
        self.assertEqual((character["id"], character["portrait_id"], character["profile_version"]), ("31", "11", 7))
        self.assertEqual(character["profile"]["height_cm"], "171.25")
        self.assertEqual(character["profile"]["origin_post_urls"], [])
        self.assertNotIn("village_id", character["profile"])
        self.assertIn("overview", {section["key"] for section in character["sections"]})
        sections = {entry["key"]: entry for entry in character["sections"]}
        self.assertNotIn("lines", sections["social"])
        social = sections["social"]["groups"][0]
        self.assertEqual(("Переговоры", "Свой текст"), (social["title"], social["text"]))
        self.assertEqual([{"label": "Базовое значение", "value": "20"}], sections["stats"]["groups"][0]["entries"])
        self.assertIsNone(character["appearance"])
        self.queries.get_dossier.assert_awaited_once_with(telegram_id=51, character_id=31)

    async def test_foreign_attachment_is_never_downloaded(self):
        self.attachments.get.return_value = SimpleNamespace(target_kind="character", target_id=32)
        with self.assertRaises(HTTPException) as raised:
            await player_dossier.download_attachment(self.request(), 121, 51)
        self.assertEqual(raised.exception.status_code, 404)
        self.attachments.download.assert_not_awaited()

    async def test_upload_rejects_an_oversize_stream_before_storage(self):
        with patch.object(web_http, "MAX_DOCUMENT_BYTES", 4):
            with self.assertRaises(HTTPException) as raised:
                await player_dossier.upload_attachment(self.request(b"123", b"45"), 51, Response(), "file.txt", "retry")
        self.assertEqual(raised.exception.status_code, 413)
        self.attachments.upload.assert_not_awaited()

    async def test_upload_and_download_keep_scope_filename_and_retry_key(self):
        item = SimpleNamespace(
            attachment_id=20,
            target_kind="character",
            target_id=31,
            file_name="Хроника.txt",
            is_image=False,
            is_main=False,
            byte_size=3,
        )
        self.attachments.upload.return_value = item
        self.attachments.get.return_value = item
        self.attachments.download.return_value = SimpleNamespace(attachment=item, content=b"abc")
        filename = quote(item.file_name, safe="")
        result = await player_dossier.upload_attachment(self.request(b"abc"), 51, Response(), filename, "request-id")
        self.assertEqual(result, {"id": "20", "name": item.file_name, "size": 3, "kind": "file", "is_main": False})
        self.attachments.upload.assert_awaited_once_with(
            telegram_id=51,
            target_kind="character",
            target_id=31,
            content=b"abc",
            filename=item.file_name,
            submission_key="request-id",
        )
        download = await player_dossier.download_attachment(self.request(), 20, 51)
        self.assertEqual(download.body, b"abc")
        self.assertEqual(download.media_type, "application/octet-stream")
        self.assertTrue(download.headers["content-disposition"].endswith(filename))
