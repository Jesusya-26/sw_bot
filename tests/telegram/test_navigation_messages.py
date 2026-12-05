"""Navigation cards preserve routes and explain empty results."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.identity import Actor
from sw_bot.interfaces.telegram.handlers import navigation
from sw_bot.modules.workflow.contracts import RequestDTO
from tests.telegram.test_review_editor_navigation import ConversationStore


class NavigationMessageTests(unittest.IsolatedAsyncioTestCase):
    async def _request_card_buttons(
        self, actor, *, status="pending", payload=None, result_character_id=None, request_type="character_profile"
    ):
        message = SimpleNamespace(answer=AsyncMock())
        request = RequestDTO(
            request_id=7,
            request_type=request_type,
            status=status,
            submitter_user_id=1,
            subject_character_id=12 if request_type == "manual_adjustment" else None,
            subject_village_id=2,
            payload=payload or {},
            result_character_id=result_character_id,
        )
        services = SimpleNamespace(
            requests=SimpleNamespace(get_request=AsyncMock(return_value=request)),
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=actor)),
            character_queries=SimpleNamespace(get_dossier=AsyncMock(return_value=SimpleNamespace(name="Герой"))),
        )
        await navigation.request_card(message, services, 101, 7)
        buttons = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        return {button.callback_data: button.text for row in buttons for button in row}

    async def test_pending_superadmin_request_can_open_review(self):
        buttons = await self._request_card_buttons(
            Actor(user_id=1, is_blocked=False, is_superadmin=True, admin_village_ids=frozenset())
        )
        self.assertEqual(buttons.get("sw:review:7"), "Рассмотреть заявку")
        self.assertIn("sw:cancelask:7", buttons)
        self.assertFalse(any(callback.startswith("sw:approve:") for callback in buttons))

    async def test_own_request_offers_review_only_to_its_village_admin(self):
        for actor in (Actor(1, False, False, frozenset()), Actor(1, False, False, frozenset({3}))):
            with self.subTest(actor=actor):
                buttons = await self._request_card_buttons(actor)
                self.assertNotIn("sw:review:7", buttons)
        buttons = await self._request_card_buttons(Actor(1, False, False, frozenset({2})))
        self.assertIn("sw:review:7", buttons)

    async def test_decided_superadmin_request_does_not_offer_review(self):
        for status in ("approved", "rejected", "cancelled"):
            with self.subTest(status=status):
                buttons = await self._request_card_buttons(
                    Actor(user_id=1, is_blocked=False, is_superadmin=True, admin_village_ids=frozenset()), status=status
                )
                self.assertNotIn("sw:review:7", buttons)
                self.assertNotIn("sw:cancelask:7", buttons)

    async def test_imported_request_offers_sections_separately_from_source_and_character(self):
        buttons = await self._request_card_buttons(
            Actor(1, False, False, frozenset()),
            payload={"schema_version": 1, "profile": {"name": "Герой"}},
            status="approved",
            result_character_id=12,
        )
        self.assertEqual(buttons.get("sw:dview:7"), "Досье по разделам")
        self.assertIn("sw:rsources:7", buttons)
        self.assertIn("sw:char:12", buttons)

    async def test_profile_changes_and_non_snapshot_payloads_do_not_offer_dossier_sections(self):
        for payload in (
            {"name": "Новое имя"},
            {"profile": {"name": "Герой"}},
            {"schema_version": 1, "profile": "Герой"},
        ):
            with self.subTest(payload=payload):
                buttons = await self._request_card_buttons(Actor(1, False, False, frozenset()), payload=payload)
                self.assertNotIn("sw:dview:7", buttons)

    async def test_empty_sources_can_return_to_the_request(self):
        message = SimpleNamespace(answer=AsyncMock())
        services = SimpleNamespace(workflow=SimpleNamespace(list_sources=AsyncMock(return_value=[])))
        await navigation.show_sources(message, services, 101, 7, request=True)
        answer = message.answer.call_args
        self.assertIsNotNone(answer.kwargs["reply_markup"])
        buttons = answer.kwargs["reply_markup"].inline_keyboard
        self.assertIn("sw:req:7", [button.callback_data for row in buttons for button in row])
        self.assertTrue(answer.kwargs.get("entities"))

    async def test_rejected_dossier_proposal_offers_correction_only_to_submitter(self):
        for user_id, expected in ((1, True), (2, False)):
            with self.subTest(user_id=user_id):
                buttons = await self._request_card_buttons(
                    Actor(user_id, False, True, frozenset()),
                    status="rejected",
                    request_type="manual_adjustment",
                    payload={
                        "proposal_kind": "dossier_change",
                        "effects": [{"kind": "wallet", "character_id": 12, "amount_ryo": 1}],
                    },
                )
                self.assertEqual("sw:retrychange:7" in buttons, expected)

    async def test_my_requests_displays_status_before_the_description(self):
        message = SimpleNamespace(answer=AsyncMock())
        requests = [
            RequestDTO(index, "post", status, 1, 2, None, description="Пост " * 30)
            for index, status in enumerate(("pending", "approved", "rejected", "cancelled"), 1)
        ]
        services = SimpleNamespace(requests=SimpleNamespace(list_my_requests=AsyncMock(return_value=requests)))
        await navigation.requests_list(message, services, 101)
        rows = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        for row, status in zip(rows, ("На рассмотрении", "Одобрена", "Отклонена", "Отменена"), strict=True):
            self.assertIn(status, row[0].text)

    async def test_more_exposes_help_and_pass(self):
        message = SimpleNamespace(answer=AsyncMock())
        await navigation.show_more(message)
        rows = message.answer.call_args.kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].callback_data for row in rows], ["sw:help", "sw:pass", "sw:home"])

    async def test_character_submenus_explain_their_different_destinations(self):
        """Describe which content each submenu opens alongside its actual buttons."""
        services = SimpleNamespace(
            character_queries=SimpleNamespace(get_dossier=AsyncMock(return_value=SimpleNamespace(name="Герой")))
        )
        for sections, destination in ((True, "раздел"), (False, "PDF")):
            with self.subTest(sections=sections):
                message = SimpleNamespace(answer=AsyncMock())
                await navigation.character_menu(message, services, 101, 12, sections=sections)
                answer = message.answer.call_args
                self.assertIn(destination, answer.args[0].partition("\n\n")[2])
                self.assertIsNotNone(answer.kwargs["reply_markup"])

    async def test_character_card_groups_sections_and_preserves_private_actions(self):
        message = SimpleNamespace(answer=AsyncMock())
        services = SimpleNamespace(
            attachments=SimpleNamespace(get_main=AsyncMock(return_value=None)),
            character_queries=SimpleNamespace(
                get_current=AsyncMock(return_value=SimpleNamespace(character_id=12)),
                get_dossier=AsyncMock(
                    return_value=SimpleNamespace(
                        village_id=2, status="active", sections={"profile": {"name": "<i>Герой & имя</i>"}}
                    )
                ),
            ),
            identity=SimpleNamespace(
                get_actor=AsyncMock(return_value=Actor(1, False, False, frozenset())),
                get_presentation_mode=AsyncMock(return_value=False),
            ),
            conversations=SimpleNamespace(get_character_draft=AsyncMock(return_value=None)),
        )
        await navigation.character_card(message, services, 101, 12)
        answer = message.answer.call_args
        buttons = answer.kwargs["reply_markup"].inline_keyboard
        self.assertEqual(len(buttons[0]), 2)
        callbacks = [button.callback_data for row in buttons for button in row]
        self.assertIn("sw:sec:12:equipment", callbacks)
        self.assertIn("sw:sec:12:stats", callbacks)
        self.assertIn("sw:changes:12", callbacks)
        self.assertIn("sw:posts:12:1", callbacks)
        self.assertEqual(1, callbacks.count("sw:changes:12"))
        self.assertNotIn("sw:postnew:12", callbacks)
        self.assertNotIn("sw:chgedit:12:profile:overview", callbacks)
        self.assertNotIn("sw:chgedit:12:status:overview", callbacks)
        self.assertNotIn("sw:sources:12", callbacks)
        self.assertNotIn("sw:adjust:12", callbacks)
        self.assertIn("<i>Герой & имя</i>", answer.args[0])
        self.assertIsNone(answer.kwargs["parse_mode"])

    async def test_empty_search_explains_the_result_and_offers_search_again(self):
        message = SimpleNamespace(answer=AsyncMock())
        services = SimpleNamespace(
            character_queries=SimpleNamespace(list_visible=AsyncMock(return_value=[])),
            identity=SimpleNamespace(get_actor=AsyncMock(return_value=Actor(1, False, False, frozenset()))),
            conversations=ConversationStore(),
        )
        await navigation.character_list(message, services, 101, search="<b>Никто</b>")
        answer = message.answer.call_args
        self.assertIn("<b>Никто</b>", answer.args[0])
        self.assertIsNone(answer.kwargs["parse_mode"])
        buttons = answer.kwargs["reply_markup"].inline_keyboard
        self.assertIn("sw:searchchars:0", [button.callback_data for row in buttons for button in row])


if __name__ == "__main__":
    unittest.main()
