"""Village cards expose readable public sections and bounded navigation."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.handlers.navigation import show_village
from sw_bot.interfaces.telegram.handlers.village_views import handle_village_callback
from sw_bot.interfaces.telegram.text import editing_message
from sw_bot.interfaces.telegram.village_view import render_section_item, render_village_card


def village(**extra):
    return SimpleNamespace(
        village_id=1,
        name="Коноха",
        data={
            "code": "konoha",
            "full_name": "Конохагакуре",
            "leader_name": "Фугаку Учиха",
            "active_characters": 1,
            "farm_count": 14,
            "mine_count": 11,
            "shinobi_capacity": 28,
            "building_counts": {"industrial": 15, "entertainment": 19},
            "team_count": 3,
            "mission_statistics": [{"mission_rank": "D", "success_count": 29, "failure_count": 0}],
            "budget_enabled": True,
            "buildings_enabled": True,
            **extra,
        },
    )


def services(view=None, admin=False):
    return SimpleNamespace(
        villages=SimpleNamespace(
            get_my_village=AsyncMock(return_value=view or village()),
            get_public_card=AsyncMock(return_value=view or village()),
            get_admin_details=AsyncMock(return_value=view or village()),
            get_section=AsyncMock(return_value={"items": [], "has_more": False, "next_cursor": None}),
            get_building_types=AsyncMock(return_value={"items": [], "has_more": False, "next_cursor": None}),
            get_entry=AsyncMock(),
            get_source=AsyncMock(),
        ),
        identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(1, False, admin, frozenset()))),
        documents=SimpleNamespace(read=AsyncMock(return_value=b"{}")),
    )


def callbacks(message):
    call = message.edit_text.call_args or message.answer.call_args
    return [button.callback_data for row in call.kwargs["reply_markup"].inline_keyboard for button in row]


class VillageCardTests(unittest.IsolatedAsyncioTestCase):
    def test_opening_treasury_balance_uses_neutral_label_and_preserves_receipt(self):
        receipt = {
            "category": "opening_balance",
            "name": "Начальный остаток по подтверждённому источнику деревни",
            "description": "Начальный остаток по подтверждённому источнику деревни",
            "amount_ryo": 73525,
            "balance_after_ryo": 73525,
        }
        rendered = render_section_item("treasury", receipt)
        self.assertIn("Начальный остаток", rendered)
        self.assertNotIn("источник", rendered)
        self.assertIn("73 525 рё", rendered)
        self.assertEqual("Начальный остаток по подтверждённому источнику деревни", receipt["description"])

    async def test_village_missions_show_totals_and_only_existing_navigation(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await handle_village_callback(message, services(admin=True), 99, "vsection", ["1", "missions", "0"])
        self.assertIn("D: 29 / 0", message.answer.call_args.args[0])
        self.assertEqual(["sw:missions:mine:0", "sw:village:1:0"], callbacks(message))

    async def test_long_overview_uses_bounded_pages_and_edits_current_screen(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with editing_message(message):
            await show_village(message, services(village(description="Описание. " * 1000), admin=True), 99)
        message.answer.assert_not_awaited()
        assert "sw:vcard:1:1" in callbacks(message)

    async def test_long_list_names_stay_bounded_and_full_name_is_in_entry(self):
        api = services()
        api.villages.get_section.return_value = {
            "items": [{"kind": "team", "id": index, "name": "🌳" * 256} for index in range(1, 9)],
            "has_more": False,
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with editing_message(message):
            await handle_village_callback(message, api, 99, "vsection", ["1", "teams", "0"])
        message.answer.assert_not_awaited()
        assert "sw:ventry:1:teams:1:0" in callbacks(message)

    def test_private_summary_requires_administrative_rendering_even_for_a_full_dto(self):
        view = village(
            budget_ryo=73525,
            source_storage_key="secret",
            awareness=[{"target_name": "Ива", "value": 9}],
        )
        public = render_village_card(view)
        private = render_village_card(view, administrative=True)
        for value in ("Фугаку Учиха", "1 / 28", "73 525", "Ива: 9/10"):
            self.assertNotIn(value, public)
            self.assertIn(value, private)
        self.assertTrue(all(value not in private for value in ("konoha", "full_name", "secret")))

    async def test_public_card_navigation_edits_one_message(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with editing_message(message):
            await show_village(message, services(), 99)
        message.answer.assert_not_awaited()
        assert "sw:vsection:1:buildings:0" in callbacks(message)
        assert "sw:vsection:1:treasury:0" not in callbacks(message)

    async def test_village_without_infrastructure_has_no_treasury_or_building_actions(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await show_village(message, services(village(budget_enabled=False, buildings_enabled=False), admin=True), 99)
        assert not any(":treasury:" in key or ":buildings:" in key for key in callbacks(message))

    async def test_roster_does_not_offer_foreign_character_dossiers_to_player(self):
        api = services()
        api.villages.get_section.return_value = {
            "items": [{"kind": "character", "id": 4, "name": "Куби Номи", "rank_name": "Чунин"}],
            "has_more": False,
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        assert await handle_village_callback(message, api, 99, "vsection", ["1", "shinobi", "0"])
        assert "Куби Номи" in message.answer.call_args.args[0]
        assert not any(key.startswith("sw:char:") for key in callbacks(message))
        assert "sw:village:1:0" in callbacks(message)

    async def test_long_building_preserves_text_with_paged_edit_and_back(self):
        api = services()
        api.attachments = SimpleNamespace(list_for_target=AsyncMock(return_value=SimpleNamespace(items=())))
        api.villages.get_entry.return_value = {
            "name": "Больница",
            "body": "Подробное описание.\n" * 700,
            "source_url": "https://t.me/c/3100007449/17",
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        with editing_message(message):
            await handle_village_callback(message, api, 99, "vbdetail", ["1", "17", "description", "0"])
        message.answer.assert_not_awaited()
        assert "sw:vbdetail:1:17:description:1" in callbacks(message)
        assert "sw:ventry:1:buildings:17" in callbacks(message)

    async def test_source_export_has_no_navigation_or_download_action(self):
        api = services(admin=True)
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock(), answer_document=AsyncMock())
        api.villages.get_admin_details.return_value = village(source_storage_key="private/source.json")
        await show_village(message, api, 99)
        self.assertFalse(any(key.startswith("sw:vsrc:") for key in callbacks(message)))
        self.assertIn("sw:vmanage:1", callbacks(message))
        self.assertFalse(await handle_village_callback(message, api, 99, "vsrc", ["1"]))
        message.answer_document.assert_not_awaited()

    async def test_menu_separates_teams_and_organizations(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await show_village(message, services(admin=True), 99)
        self.assertIn("sw:vsection:1:teams:0", callbacks(message))
        self.assertIn("sw:vsection:1:organizations:0", callbacks(message))

    async def test_entry_displays_native_members_and_document_links_without_source_footer(self):
        api = services(admin=True)
        api.villages.get_entry.return_value = {
            "name": "Разведчики",
            "body": "Правила: https://example.org/rules",
            "source_url": "https://example.org/provenance",
            "members": [{"character_id": 11, "name": "Куби Номи", "role": "Лидер"}],
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await handle_village_callback(message, api, 99, "ventry", ["1", "teams", "1", "0"])
        text = message.answer.call_args.args[0]
        self.assertIn("Куби Номи · Лидер", text)
        self.assertIn("https://example.org/rules", text)
        self.assertNotIn("https://example.org/provenance", text)
        self.assertNotIn("Источник:", text)
        self.assertIn("sw:vmedit:1:teams:1", callbacks(message))

    async def test_organization_entry_returns_to_organization_list(self):
        api = services()
        api.villages.get_entry.return_value = {"name": "Организация", "body": "Правила", "members": []}
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await handle_village_callback(message, api, 99, "ventry", ["1", "organizations", "1", "0"])
        self.assertIn("sw:vsection:1:organizations:0", callbacks(message))
        self.assertIn("Участники пока не назначены.", message.answer.call_args.args[0])

    async def test_building_filter_is_kept_on_next_and_previous_pages(self):
        api = services(admin=True)
        api.villages.get_section.return_value = {
            "items": [{"id": 4, "name": "Стена", "kind": "building", "building_type_code": "defensive"}],
            "has_more": True,
            "next_cursor": 16,
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        self.assertTrue(await handle_village_callback(message, api, 99, "vbfilter", ["1", "2", "8"]))
        self.assertIn("Стена", message.answer.call_args.args[0])
        self.assertIn("sw:vbfilter:1:2:0", callbacks(message))
        self.assertIn("sw:vbfilter:1:2:16", callbacks(message))
        self.assertIn("sw:vbtypes:1:0", callbacks(message))
        api.villages.get_section.assert_awaited_once_with(
            telegram_id=99, village_id=1, section="buildings", cursor=8, limit=8, building_type_id=2
        )

    async def test_building_type_picker_is_bounded_with_all_and_back(self):
        api = services(admin=True)
        api.villages.get_building_types.return_value = {
            "items": [{"id": index, "name": f"Тип {index}", "code": "other"} for index in range(1, 9)],
            "has_more": True,
            "next_cursor": 8,
        }
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        self.assertTrue(await handle_village_callback(message, api, 99, "vbtypes", ["1", "0"]))
        keys = callbacks(message)
        self.assertEqual(
            8, len([key for key in keys if key.startswith("sw:vbfilter:1:") and key != "sw:vbfilter:1:0:0"])
        )
        self.assertIn("sw:vbfilter:1:0:0", keys)
        self.assertIn("sw:vbtypes:1:8", keys)
        self.assertIn("sw:vsection:1:buildings:0", keys)

    async def test_suna_admin_menu_does_not_offer_awareness(self):
        message = SimpleNamespace(answer=AsyncMock(), edit_text=AsyncMock())
        await show_village(
            message, services(village(code="suna", budget_enabled=False, buildings_enabled=False), admin=True), 99
        )
        self.assertFalse(any(":awareness:" in key for key in callbacks(message)))
