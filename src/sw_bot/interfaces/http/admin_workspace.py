"""Translate shared administrative workflows into authorized browser view frames."""

# pylint: disable=import-outside-toplevel
import asyncio
from base64 import b64decode
from binascii import Error as Base64Error
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from secrets import token_urlsafe
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.policies import require_village_admin
from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES
from sw_bot.interfaces.http.admin_dossier_forms import router as dossier_forms_router
from sw_bot.interfaces.http.admin_workspace_output import Action, WebCallback, WebMessage, WorkspaceOutput
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_dossier_content import dossier_profile, dossier_sections
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE, EntityId, RecordId, read_json_model
from sw_bot.modules.characters.queries import RosterFilters
from sw_bot.modules.conversations.service import Conversation
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app/admin", include_in_schema=False)
router.include_router(dossier_forms_router)
Token = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{16,64}$")]
Section = Literal["overview", "requests", "characters", "villages", "missions", "users", "publications"]
SECTION_CALLBACKS = {
    "characters": "sw:chars:0:0",
    "villages": "sw:villages",
    "missions": "sw:missions:admin:0",
}
FILES_IN_FORMS = {"attachment_upload"}
PLAYER_INPUTS = {"registration_input", "import_collect", "import_edit", "pass_appearance_input"}
STALE_SCREEN = "Экран устарел. Открой управление заново."


class Upload(BaseModel):
    """A bounded browser upload, decoded after checking the active form."""

    model_config = ConfigDict(extra="forbid", strict=True)
    name: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    media_type: Annotated[str, StringConstraints(max_length=128)] = ""
    data: Annotated[str, StringConstraints(min_length=4, max_length=((MAX_DOCUMENT_BYTES + 2) // 3) * 4)]

    def read(self):
        """Return file bytes without trusting a client path or media type."""
        name = PureWindowsPath(self.name).name
        if not name or any(ord(char) < 32 for char in name):
            raise HTTPException(422, "У файла недопустимое имя.")
        try:
            content = b64decode(self.data, validate=True)
        except (Base64Error, ValueError):
            raise HTTPException(422, "Не удалось прочитать файл.") from None
        if not content or len(content) > MAX_DOCUMENT_BYTES:
            raise HTTPException(413, "Максимальный размер файла — 10 МБ.")
        return name, content


class WorkspaceCommand(BaseModel):
    """Accept either an administration section or one input from the current frame."""

    model_config = ConfigDict(extra="forbid", strict=True)
    view: Token | None = None
    section: Section | None = None
    request_id: EntityId | None = None
    character_id: EntityId | None = None
    character_section: (
        Literal["overview", "stats", "equipment", "combat", "social", "features", "statistics"] | None
    ) = None
    village_id: EntityId | None = None
    village_building_id: EntityId | None = None
    village_new_building: bool = False
    mission_id: EntityId | None = None
    character_query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)] | None = None
    character_archived: bool = False
    action: Token | None = None
    lookup_query: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    text: Annotated[str, StringConstraints(min_length=1, max_length=1_000_000)] | None = None
    upload: Upload | None = None

    @model_validator(mode="after")
    def check_command(self):
        """Do not accept raw Telegram callbacks, multiple inputs or unbound actions."""
        count = sum(value is not None for value in (self.action, self.text, self.upload, self.lookup_query))
        if (self.view is None and count != 0) or (self.view is not None and count != 1):
            raise ValueError("Нужно одно действие с текущего экрана.")
        if self.section is not None and self.view is not None:
            raise ValueError("Раздел открывается отдельным действием.")
        if self.request_id is not None and self.section != "requests":
            raise ValueError("Заявку можно открыть только в разделе заявок.")
        if self.character_id is not None and self.section != "characters":
            raise ValueError("Персонажа можно открыть только в разделе персонажей.")
        if self.character_section is not None and self.character_id is None:
            raise ValueError("Выберите персонажа.")
        if self.village_id is not None and self.section != "villages":
            raise ValueError("Деревню можно открыть только в разделе деревень.")
        if (self.village_building_id is not None or self.village_new_building) and self.village_id is None:
            raise ValueError("Выберите деревню.")
        if self.village_building_id is not None and self.village_new_building:
            raise ValueError("Выберите одно действие с сооружением.")
        if self.mission_id is not None and self.section != "missions":
            raise ValueError("Миссию можно открыть только в разделе миссий.")
        if self.character_query is not None and (self.section != "characters" or self.character_id is not None):
            raise ValueError("Поиск доступен только в списке персонажей.")
        if any(
            isinstance(value, str) and int(value) >= 2**63
            for value in (
                self.request_id,
                self.character_id,
                self.village_id,
                self.mission_id,
                self.village_building_id,
            )
        ):
            raise ValueError("Номер записи слишком велик.")
        return self


@dataclass(frozen=True)
class Frame:
    """Retain only live controls, input scope and a role fingerprint."""

    token: str
    roles: tuple
    section: Section
    form: tuple | None
    actions: dict[str, Action]
    allowed_input: dict | None
    catalog_picker: bool = False


@dataclass(frozen=True)
class Submission:
    """Pair a consumed browser frame with the validated input it received."""

    frame: Frame
    state: Conversation | None
    action: Action | None
    upload: tuple[str, bytes] | None


def _roles(actor):
    """Fingerprint the current administrative scope for the active screen."""
    return actor.is_superadmin, tuple(sorted(actor.admin_village_ids)), actor.is_questionnaire_reviewer


def _revision(state):
    """Identify the exact form offered to the browser."""
    return (state.draft_id, state.revision, state.step) if state else None


def _sections(roles):
    """Mirror the role gates of the Telegram administration menu."""
    sections = ["overview", "requests"]
    if roles[0] or roles[1]:
        sections += ["characters", "villages", "missions"]
    if roles[0]:
        sections += ["users", "publications"]
    return sections


def _character_edit_target(section, state):
    """Keep the character's tools visible while an authorized edit form is open."""
    if section != "characters" or state is None:
        return {}
    character_id = state.payload.get("character_id")
    if (
        isinstance(character_id, int)
        and character_id > 0
        and state.payload.get("mode") in {"profile", "status", "adjust"}
    ):
        return {"editing_character_id": str(character_id)}
    return {}


# pylint: disable-next=too-few-public-methods
class AdminWorkspace:
    """Run administrative actions through the shared workflow handlers.

    Browser requests use view tokens and a separate conversation
    scope. Each action is bound to the exact form and roles that produced it.
    """

    def __init__(self):
        """Bound the number of active browser frames and serialize per account."""
        self._frames: OrderedDict[int, Frame] = OrderedDict()
        self._locks = tuple(asyncio.Lock() for _ in range(32))

    async def run(self, services, telegram_id: int, command: WorkspaceCommand) -> dict:
        """Serialize actions for the same account and recheck administrative access.

        A new navigation discards the previous frame. Submissions must present
        that frame's token and one of its declared inputs or actions.
        """
        async with self._locks[telegram_id % len(self._locks)]:
            actor = await services.identity.get_actor(telegram_id=telegram_id)
            roles = _roles(actor)
            if not any(roles):
                self._frames.pop(telegram_id, None)
                raise HTTPException(403, "Раздел доступен только администрации.")
            return await self._advance(services, telegram_id, roles, command)

    async def _advance(self, services, telegram_id, roles, command):
        """Render a fresh frame after an authorized navigation or form input."""
        from sw_bot.interfaces.telegram.text import workspace_output

        output = WorkspaceOutput()
        sections = _sections(roles)
        validation_error = None
        request_queue = False
        with workspace_output(output.card):
            if command.view is None:
                section = command.section or "overview"
                if section not in sections:
                    raise HTTPException(403, "Этот раздел недоступен для твоей роли.")
                self._frames.pop(telegram_id, None)
                request_queue = await self._navigate(services, WebMessage(telegram_id, output), section, command)
            else:
                submission = await self._take(services, telegram_id, roles, command)
                section = submission.frame.section
                if submission.action is not None:
                    if submission.action.value == "sw:admin":
                        await self._leave_form(services, telegram_id)
                        section = "overview"
                    elif section == "requests" and submission.action.value == "sw:qback":
                        await self._leave_form(services, telegram_id)
                        request_queue = True
                    else:
                        await self._callback(
                            services,
                            WebMessage(telegram_id, output, anchors=submission.action.anchors),
                            submission.action.value,
                        )
                elif command.lookup_query is not None:
                    await self._search_catalog(
                        services, WebMessage(telegram_id, output), submission.state, command.lookup_query
                    )
                else:
                    validation_error = await self._submit(
                        services,
                        WebMessage(telegram_id, output, text=command.text, upload=submission.upload),
                        submission.state,
                    )
        if _roles(await services.identity.get_actor(telegram_id=telegram_id)) != roles:
            raise HTTPException(409, STALE_SCREEN)
        state = await services.conversations.get(telegram_id=telegram_id)
        input_fields = await self._input(services, telegram_id, state)
        frame = Frame(
            token_urlsafe(18),
            roles,
            section,
            _revision(state),
            output.actions,
            input_fields,
            output.present_choices(state),
        )
        self._frames[telegram_id] = frame
        self._frames.move_to_end(telegram_id)
        if len(self._frames) > 128:
            self._frames.popitem(last=False)
        return {
            "view": frame.token,
            "cards": output.cards,
            "input": input_fields,
            "alerts": output.alerts,
            "is_superadmin": roles[0],
            "section": section,
            "sections": sections,
            **_character_edit_target(section, state),
            **({"request_queue": True} if request_queue else {}),
            **({"validation_error": validation_error} if validation_error is not None else {}),
        }

    @staticmethod
    async def _search_catalog(services, message, state, query):
        """Refresh the current catalog choices in place with a new revision."""
        from sw_bot.interfaces.telegram.handlers.form_common import lookup_choice

        lookup = state.payload["_prompt"]["catalog_lookup"]
        await lookup_choice(
            message, services, message.from_user.id, state.payload, lookup["kind"], state.step, state, query
        )

    async def _navigate(self, services, message, section, command):
        """Choose a server-owned route, including scoped review of a requested ID."""
        telegram_id = message.from_user.id
        if section == "overview":
            await self._resume(services, telegram_id, message.output)
            return False
        await self._leave_form(services, telegram_id)
        if section in {"users", "publications"}:
            return False
        if command.mission_id is not None:
            await self._callback(services, message, f"sw:mission:{command.mission_id}")
        elif command.village_id is not None:
            from sw_bot.interfaces.telegram.handlers.village_views import show_village_card

            village_id = int(command.village_id)
            require_village_admin(await services.identity.get_actor(telegram_id=telegram_id), village_id)
            if command.village_building_id is not None:
                await self._callback(
                    services, message, f"sw:ventry:{command.village_id}:buildings:{command.village_building_id}"
                )
            elif command.village_new_building:
                await self._callback(services, message, f"sw:vmnew:{command.village_id}:buildings")
            else:
                await show_village_card(message, services, telegram_id, village_id, private=True)
        elif command.character_query is not None:
            from sw_bot.interfaces.telegram.handlers.navigation import character_list

            await character_list(
                message, services, telegram_id, archived=command.character_archived, search=command.character_query
            )
        else:
            return await self._navigate_target(services, message, section, command)
        return False

    async def _navigate_target(self, services, message, section, command):
        """Open a browser directory or its selected request or character."""
        target_id = command.request_id or command.character_id
        if section == "requests" and target_id is None:
            return True
        callback = (
            SECTION_CALLBACKS[section]
            if target_id is None
            else (f"sw:review:{target_id}" if section == "requests" else f"sw:char:{target_id}")
        )
        if command.character_section is not None:
            callback = f"sw:sec:{command.character_id}:{command.character_section}"
        try:
            await self._callback(services, message, callback)
        except (AccessDeniedError, EntityNotFoundById):
            if target_id is None:
                raise
            raise HTTPException(
                404, "Заявка недоступна." if section == "requests" else "Персонаж недоступен."
            ) from None
        return False

    @staticmethod
    async def _leave_form(services, telegram_id):
        """Exit a browser form while keeping the moderator's saved queue filters."""
        from sw_bot.interfaces.telegram.handlers.form_common import finish_review_input

        state = await services.conversations.get(telegram_id=telegram_id)
        if state is not None and state.step != "review_queue":
            await finish_review_input(services, telegram_id)

    @staticmethod
    async def _callback(services, message, value):
        """Invoke a callback that was issued by an administrative screen."""
        from sw_bot.interfaces.telegram.handlers.application import on_callback

        await on_callback(WebCallback(message, value), services)

    async def _submit(self, services, message, state):
        """Treat browser text as form data and rotate the frame after correctable errors."""
        from sw_bot.interfaces.telegram.handlers.forms import handle_form_message
        from sw_bot.interfaces.telegram.handlers.shinobipass import handle_message as handle_pass_message

        telegram_id = message.from_user.id
        if not await self._input(services, telegram_id, state):
            raise HTTPException(409, STALE_SCREEN)
        try:
            if await handle_pass_message(message, services, telegram_id, state):
                return None
            if await handle_form_message(message, services, telegram_id, state):
                return None
        except ConflictError:
            raise
        except ApplicationValidationError as exc:
            current = await services.conversations.get(telegram_id=telegram_id)
            if _revision(current) != _revision(state) or not await self._input(services, telegram_id, current):
                raise
            message.output.clear()
            await self._resume(services, telegram_id, message.output)
            return exc.public_message
        raise HTTPException(409, STALE_SCREEN)

    async def _take(self, services, telegram_id, roles, command):
        """Consume a current frame once so that stale confirmations cannot be sent again."""
        frame = self._frames.get(telegram_id)
        if frame is None or command.view != frame.token or roles != frame.roles:
            raise HTTPException(409, STALE_SCREEN)
        state = await services.conversations.get(telegram_id=telegram_id)
        if _revision(state) != frame.form:
            raise HTTPException(409, STALE_SCREEN)
        action = frame.actions.get(command.action) if command.action else None
        if command.action and action is None:
            raise HTTPException(409, STALE_SCREEN)
        if command.lookup_query is not None and not frame.catalog_picker:
            raise HTTPException(409, STALE_SCREEN)
        upload = None
        if command.upload is not None:
            if not frame.allowed_input or not frame.allowed_input["file"]:
                raise HTTPException(409, "Этот экран не принимает файлы.")
            upload = command.upload.read()
        if command.text is not None and (not frame.allowed_input or not frame.allowed_input["text"]):
            raise HTTPException(409, "Этот экран не принимает текст.")
        del self._frames[telegram_id]
        return Submission(frame, state, action, upload)

    async def _resume(self, services, telegram_id, output):
        """Restore an authorized input prompt after reopening the browser panel."""
        from sw_bot.interfaces.telegram.handlers.input_navigation import resume_input

        state = await services.conversations.get(telegram_id=telegram_id)
        if await self._input(services, telegram_id, state):
            await resume_input(WebMessage(telegram_id, output), services, telegram_id, state)

    @staticmethod
    async def _input(services, telegram_id, state):
        """Request input only for a currently authorized form, never a stale menu."""
        from sw_bot.interfaces.telegram.handlers.input_navigation import accepts_input, describe_input

        if not accepts_input(state) or state.step in PLAYER_INPUTS or state.step.startswith("catalog_admin"):
            return None
        try:
            label = await describe_input(services, telegram_id, state)
        except (AccessDeniedError, EntityNotFoundById, ApplicationValidationError):
            return None
        fields = {"label": label, "text": True, "file": state.step in FILES_IN_FORMS}
        if state.step == "reject_reason":
            fields["purpose"] = "rejection"
        return fields


@router.get("")
async def admin_page():
    """Serve only the public page shell before Telegram authorizes an actor."""
    return mini_app_page("admin.html")


@router.get("/characters/directory")
async def admin_character_directory(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    q: Annotated[str, Query(max_length=128)] = "",
    archived: bool = False,
    village_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    rank_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    class_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    clan_id: Annotated[int | None, Query(gt=0, lt=2**63)] = None,
    cursor: Annotated[int, Query(ge=0, lt=2**63)] = 0,
):
    """Fetch a filtered roster page without changing browser or bot navigation state."""
    response.headers.update(PRIVATE)
    queries = request.app.state.runtime.services.character_queries
    page_size = 15
    try:
        entries = await queries.list_visible(
            telegram_id=telegram_id,
            search=q.strip(),
            cursor=cursor,
            limit=page_size + 1,
            village_id=village_id,
            archived=archived,
            filters=RosterFilters(rank_id=rank_id, class_id=class_id, clan_id=clan_id),
        )
        choices = await queries.roster_choices(telegram_id=telegram_id)
    except AccessDeniedError as exc:
        raise HTTPException(403, "Раздел доступен только администрации.", headers=PRIVATE) from exc
    return {
        "items": [
            {
                "id": str(entry.character_id),
                "name": entry.name,
                "village": entry.village_name,
                "rank": entry.rank_name,
                "status": entry.status,
                "can_open_dossier": entry.can_open_dossier,
            }
            for entry in entries[:page_size]
        ],
        "choices": choices,
        "next_cursor": str(entries[page_size - 1].character_id) if len(entries) > page_size else None,
    }


@router.get("/characters/{character_id}/dossier/{category}")
async def admin_dossier_section(
    request: Request, response: Response, telegram_id: PlayerIdentity, character_id: RecordId, category: str
):
    """Read one native dossier section within the current administrator's scope."""
    from sw_bot.interfaces.telegram.handlers.navigation import DOSSIER_SECTION_SELECTION

    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not (actor.is_superadmin or actor.admin_village_ids):
        raise HTTPException(403, "Раздел доступен только администрации.")
    if category not in DOSSIER_SECTION_SELECTION:
        raise HTTPException(404, "Раздел досье недоступен.")
    dossier = await services.character_queries.get_dossier(
        telegram_id=telegram_id, character_id=character_id, sections=DOSSIER_SECTION_SELECTION[category]
    )
    section = next((item for item in dossier_sections(dossier.sections) if item["key"] == category), None)
    if section is None:
        raise HTTPException(404, "Раздел досье недоступен.")
    response.headers.update(PRIVATE)
    can_manage = actor.is_superadmin or dossier.village_id in actor.admin_village_ids
    result = {
        "name": dossier.name,
        "section": section,
        "editable": dossier.status == "active" and can_manage,
        "can_manage": can_manage,
    }
    if category == "overview":
        result["character"] = {
            "id": str(character_id),
            "profile_version": dossier.profile_version,
            "profile": dossier_profile(dossier.sections["profile"]),
        }
        development = dossier.sections.get("development") or {}
        result["has_stages"] = any(
            row.get("stages") for key in ("genomes", "elements") for row in development.get(key, [])
        )
    return result


@router.post("/next")
async def admin_next(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Use a browser-specific conversation without changing the bot dialogue."""
    command = await read_json_model(request, WorkspaceCommand, maximum=14_100_000, invalid="Проверь данные формы.")
    root = request.app.state.runtime.services
    services = replace(root, conversations=root.conversations.for_web_admin())
    response.headers.update(PRIVATE)
    try:
        return await request.app.state.admin_workspace.run(services, telegram_id, command)
    except AccessDeniedError as exc:
        if exc.entity != "village":
            raise
        raise HTTPException(403, "У тебя нет прав на управление этой деревней.", headers=PRIVATE) from None
