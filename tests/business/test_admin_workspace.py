"""Check that the Mini App can drive the existing administrator workflows safely."""

import json
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException, Request, Response
from pydantic import ValidationError

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.http.admin_missions import (
    MissionCandidateFilters,
    create_mission,
    mission_candidates,
    mission_create_options,
    mission_operation,
)
from sw_bot.interfaces.http.admin_workspace import AdminWorkspace, WorkspaceCommand
from sw_bot.interfaces.http.admin_workspace_output import WorkspaceOutput
from sw_bot.interfaces.telegram.controls import inline
from sw_bot.messages import text as copy_text
from sw_bot.modules.conversations.service import ConversationService
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById


def gateway(**actor_fields):
    return SimpleNamespace(
        identity=SimpleNamespace(
            get_actor=AsyncMock(
                return_value=SimpleNamespace(
                    user_id=1,
                    is_superadmin=actor_fields.get("is_superadmin", False),
                    admin_village_ids=actor_fields.get("admin_village_ids", ()),
                    is_questionnaire_reviewer=actor_fields.get("is_questionnaire_reviewer", False),
                )
            ),
        ),
        conversations=SimpleNamespace(get=AsyncMock(return_value=None), clear=AsyncMock()),
    )


class AdminWorkspaceTests(IsolatedAsyncioTestCase):
    async def test_native_mission_form_filters_scopes_and_submits_complete_briefing(self):
        services = gateway(admin_village_ids=(2,))
        services.catalogs = SimpleNamespace(
            search_entries=AsyncMock(
                return_value=[
                    {"village_id": 1, "name": "Ива"},
                    {"village_id": 2, "name": "Коноха"},
                ]
            )
        )
        save = AsyncMock(return_value=SimpleNamespace(mission_id=71))
        services.missions = SimpleNamespace(create_mission=save)
        app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(services=services)))
        data = {
            "village_id": "2",
            "title": "Доставка",
            "description": "Доставить письмо.",
            "mission_rank": "D",
            "mission_kind": "ordinary",
            "max_participants": 3,
            "submission_key": "00000000-0000-4000-8000-000000000001",
            "notification_village_ids": ["2"],
        }
        receive = AsyncMock(return_value={"type": "http.request", "body": json.dumps(data).encode()})
        request = Request({"type": "http", "headers": [], "app": app}, receive)
        options = await mission_create_options(request, Response(), 100)
        self.assertEqual([{"id": "2", "name": "Коноха"}], options["villages"])
        self.assertFalse(options["global"])
        self.assertEqual({"id": "71"}, await create_mission(request, Response(), 100))
        save.assert_awaited_once_with(telegram_id=100, **{**data, "village_id": 2, "notification_village_ids": [2]})

    async def test_native_mission_roster_keeps_revision_and_large_ids(self):
        services = gateway(admin_village_ids=(2,))
        candidate = 2**53 + 1
        find = AsyncMock(return_value=[{"character_id": candidate, "name": "Участник"}])
        replace = AsyncMock()
        services.missions = SimpleNamespace(list_assignment_candidates=find, replace_participant=replace)
        app = SimpleNamespace(state=SimpleNamespace(runtime=SimpleNamespace(services=services)))
        data = {"action": "replace", "revision": 8, "character_id": "17", "replacement_id": str(candidate)}
        receive = AsyncMock(return_value={"type": "http.request", "body": json.dumps(data).encode()})
        request = Request({"type": "http", "headers": [], "app": app}, receive)
        matches = await mission_candidates(request, Response(), 100, 71, MissionCandidateFilters(q="Участник"))
        self.assertEqual([{"id": str(candidate), "name": "Участник"}], matches["items"])
        self.assertEqual(204, (await mission_operation(request, 100, 71)).status_code)
        replace.assert_awaited_once_with(
            telegram_id=100, mission_id=71, character_id=17, replacement_character_id=candidate, expected_revision=8
        )

    def test_form_choices_keep_the_prompt_and_cancel_action(self):
        state = SimpleNamespace(
            draft_id=7,
            revision=2,
            step="profile_field",
            payload={"choices": ["name", "age"], "_prompt": {"step": "profile_field"}},
        )
        output = WorkspaceOutput()
        output.card(
            "Профиль персонажа",
            inline(
                [
                    [("Имя", "sw:f:7:2:0")],
                    [("Возраст", "sw:f:7:2:1")],
                    [("Отменить", "sw:reset:7:2")],
                ]
            ),
        )
        self.assertFalse(output.present_choices(state))
        card = output.cards[0]
        self.assertEqual("Профиль персонажа", card["text"])
        self.assertEqual(["Имя", "Возраст"], [entry["text"] for entry in card["picker"]["entries"]])
        self.assertEqual("sw:reset:7:2", output.actions[card["rows"][0][0]["action"]].value)

    async def test_village_picker_lists_entries_and_rejects_search(self):
        workspace = AdminWorkspace()
        services = gateway(is_superadmin=True)
        search = AsyncMock(return_value=[{"village_id": 1, "name": "Ива"}, {"village_id": 2, "name": "Коноха"}])
        services.catalogs = SimpleNamespace(search_entries=search)

        def set_state(**args):
            state = SimpleNamespace(
                draft_id=7,
                revision=(args["expected_revision"] or 0) + 1,
                step=args["step"],
                payload=args["payload"],
            )
            services.conversations.get.return_value = state
            return state

        services.conversations.set = AsyncMock(side_effect=set_state)
        first = await workspace.run(services, 100, WorkspaceCommand(section="villages"))
        picker = first["cards"][0]["picker"]
        self.assertEqual(["Ива", "Коноха"], [item["text"] for item in picker["entries"]])
        self.assertEqual("village", picker["kind"])
        self.assertIsNone(picker["query"])
        search.assert_awaited_once_with(telegram_id=100, kind="village", query="", limit=50)
        with self.assertRaises(HTTPException) as unsupported:
            await workspace.run(services, 100, WorkspaceCommand(view=first["view"], lookup_query="Ива"))
        self.assertEqual(409, unsupported.exception.status_code)
        target = AsyncMock()
        with patch("sw_bot.interfaces.telegram.handlers.form_administration.show_village", target):
            await workspace.run(
                services, 100, WorkspaceCommand(view=first["view"], action=picker["entries"][1]["action"])
            )
        self.assertEqual((services, 100, 2, True), target.await_args.args[1:])

    async def test_role_controls_and_foreign_screen_cannot_be_replayed(self):
        workspace = AdminWorkspace()
        services = gateway(is_superadmin=True)
        services.missions = SimpleNamespace(list_missions=AsyncMock(return_value=[]))
        services.character_queries = SimpleNamespace(get_current=AsyncMock(return_value=None))
        current = await workspace.run(services, 100, WorkspaceCommand(section="missions"))
        self.assertTrue(current["is_superadmin"])
        self.assertEqual(current["section"], "missions")
        control = current["cards"][0]["rows"][0][0]["action"]
        self.assertNotIn("sw:", control)
        for user in (101, 100):
            with self.assertRaises(HTTPException) as response:
                await workspace.run(
                    services,
                    user,
                    WorkspaceCommand(view=current["view"], action=control + ("" if user == 101 else "x")),
                )
            self.assertEqual(response.exception.status_code, 409)
        services.identity.get_actor.return_value.is_superadmin = False
        with self.assertRaises(HTTPException) as response:
            await workspace.run(services, 100, WorkspaceCommand(view=current["view"], action=control))
        self.assertEqual(response.exception.status_code, 403)

    async def test_questionnaire_reviewer_sees_only_registration_queue_at_home(self):
        workspace = AdminWorkspace()
        services = gateway(is_questionnaire_reviewer=True)
        result = await workspace.run(services, 100, WorkspaceCommand())
        self.assertFalse(result["is_superadmin"])
        self.assertEqual(["overview", "requests"], result["sections"])
        self.assertEqual([], result["cards"])
        queue = await workspace.run(services, 100, WorkspaceCommand(section="requests"))
        self.assertTrue(queue["request_queue"])
        self.assertEqual([], queue["cards"])
        with self.assertRaises(HTTPException) as response:
            await workspace.run(services, 100, WorkspaceCommand(section="users"))
        self.assertEqual(response.exception.status_code, 403)

    async def test_mission_admin_list_excludes_player_navigation(self):
        services = gateway(is_superadmin=True)
        services.missions = SimpleNamespace(list_missions=AsyncMock(return_value=[]))
        services.character_queries = SimpleNamespace(
            get_current=AsyncMock(return_value=SimpleNamespace(character_id=1))
        )
        workspace = AdminWorkspace()
        result = await workspace.run(services, 100, WorkspaceCommand(section="missions"))
        self.assertEqual("missions", result["section"])
        buttons = [button["text"] for card in result["cards"] for row in card["rows"] for button in row]
        self.assertNotIn(copy_text("presentation.main_keyboard.text_01"), buttons)
        services.character_queries.get_current.assert_not_awaited()

    def test_telegram_home_button_returns_to_admin_overview(self):
        output = WorkspaceOutput()
        output.card("В админке", inline([[("Главное меню", "sw:home")]]))
        action = output.cards[0]["rows"][0][0]["action"]
        self.assertEqual("sw:admin", output.actions[action].value)

    async def test_invalid_form_can_be_corrected_using_a_new_view(self):
        workspace = AdminWorkspace()
        services = membership_form("grant")
        current = await workspace.run(services, 100, WorkspaceCommand())
        invalid = await workspace.run(services, 100, WorkspaceCommand(view=current["view"], text="Не число"))
        self.assertEqual(copy_text("shinobipass.prompt.grant"), invalid["validation_error"])
        self.assertEqual(current["input"], invalid["input"])
        self.assertNotEqual(current["view"], invalid["view"])
        with self.assertRaises(HTTPException) as response:
            await workspace.run(services, 100, WorkspaceCommand(view=current["view"], text="7 Исправлено"))
        self.assertEqual(response.exception.status_code, 409)
        corrected = await workspace.run(services, 100, WorkspaceCommand(view=invalid["view"], text="7 Исправлено"))
        self.assertIsNone(corrected["input"])
        self.assertNotIn("validation_error", corrected)
        self.assertEqual(7, services.conversations.set.await_args.kwargs["payload"]["days"])

    async def test_form_value_matching_player_menu_is_still_form_input(self):
        workspace = AdminWorkspace()
        services = membership_form("revoke")
        current = await workspace.run(services, 100, WorkspaceCommand())
        value = copy_text("presentation.main_keyboard.text_01")
        await workspace.run(services, 100, WorkspaceCommand(view=current["view"], text=value))
        services.character_queries.get_current.assert_not_awaited()
        self.assertEqual(value, services.conversations.set.await_args.kwargs["payload"]["reason"])

    async def test_conflicting_form_is_not_offered_for_retry(self):
        workspace = AdminWorkspace()
        services = membership_form("grant")
        services.conversations.set.side_effect = ConflictError("Состояние обновилось.")
        current = await workspace.run(services, 100, WorkspaceCommand())
        submitted = WorkspaceCommand(view=current["view"], text="7 Новое значение")
        with self.assertRaises(ConflictError):
            await workspace.run(services, 100, submitted)
        with self.assertRaises(HTTPException) as response:
            await workspace.run(services, 100, submitted)
        self.assertEqual(response.exception.status_code, 409)

    async def test_opening_request_by_id_uses_the_same_review_authorization(self):
        services = gateway(is_questionnaire_reviewer=True)
        lookup = AsyncMock(side_effect=AccessDeniedError(1, "request"))
        services.moderation = SimpleNamespace(get_review_card=lookup)
        with self.assertRaises(HTTPException) as denied:
            await AdminWorkspace().run(services, 100, WorkspaceCommand(section="requests", request_id=31))
        lookup.assert_awaited_once_with(telegram_id=100, request_id=31)
        self.assertEqual(404, denied.exception.status_code)
        lookup.side_effect = EntityNotFoundById(32, "request")
        with self.assertRaises(HTTPException) as absent:
            await AdminWorkspace().run(services, 100, WorkspaceCommand(section="requests", request_id=32))
        self.assertEqual(denied.exception.detail, absent.exception.detail)
        with self.assertRaises(ValidationError):
            WorkspaceCommand(section="overview", request_id=31)
        with self.assertRaises(ValidationError):
            WorkspaceCommand(section="requests", request_id=str(2**63))
        identifier = 2**53 + 1
        lookup.reset_mock()
        with self.assertRaises(HTTPException):
            await AdminWorkspace().run(services, 100, WorkspaceCommand(section="requests", request_id=str(identifier)))
        lookup.assert_awaited_once_with(telegram_id=100, request_id=identifier)

    async def test_request_review_back_returns_to_native_queue(self):
        services = gateway(is_questionnaire_reviewer=True)
        request = SimpleNamespace(
            request_type="character_registration", request_id=31, status="pending", subject_character_id=None
        )
        review = SimpleNamespace(request=request, version=1, can_approve=True, issues=(), snapshot={})
        services.moderation = SimpleNamespace(get_review_card=AsyncMock(return_value=review))
        workspace = AdminWorkspace()
        with patch("sw_bot.interfaces.telegram.handlers.form_review._review_content", AsyncMock(return_value="Review")):
            detail = await workspace.run(services, 100, WorkspaceCommand(section="requests", request_id=31))
        self.assertNotIn("request_queue", detail)
        back = detail["cards"][0]["rows"][-1][0]["action"]
        queue = await workspace.run(services, 100, WorkspaceCommand(view=detail["view"], action=back))
        self.assertEqual("requests", queue["section"])
        self.assertTrue(queue["request_queue"])
        self.assertEqual([], queue["cards"])

    def test_telegram_and_web_use_independent_persistent_conversations(self):
        service = ConversationService(object())
        self.assertEqual("telegram", service.draft_kind)
        self.assertEqual("web_admin", service.for_web_admin().draft_kind)


def membership_form(kind):
    """Keep a real grant/revoke handler connected to a mutable persistent form stub."""
    services = gateway(is_superadmin=True)
    services.character_queries = SimpleNamespace(get_current=AsyncMock(return_value=None))
    services.identity.get_onboarding_state = AsyncMock(return_value=SimpleNamespace(state="active"))
    services.conversations.get.return_value = SimpleNamespace(
        draft_id=7, revision=1, step="pass_membership_input", payload={"kind": kind, "user_id": 2, "operation_key": "k"}
    )

    def set_state(**args):
        state = SimpleNamespace(draft_id=7, revision=2, step=args["step"], payload=args["payload"])
        services.conversations.get.return_value = state
        return state

    services.conversations.set = AsyncMock(side_effect=set_state)
    return services
