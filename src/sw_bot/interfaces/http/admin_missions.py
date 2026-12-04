"""Expose structured mission management commands for authorized Mini App administrators."""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.player_requests import NotificationRecipients, SubmissionKey, recipient_ids
from sw_bot.interfaces.http.web_http import PRIVATE, EntityId, RecordId, read_json_model
from sw_bot.modules.missions.contracts import KINDS
from sw_bot.shared.errors.common import AccessDeniedError

router = APIRouter(prefix="/app/admin", include_in_schema=False)


class MissionBriefing(BaseModel):
    """Bound the editable briefing fields in both mission forms."""

    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=1, max_length=256, pattern=r"^[^\x00]*$")
    description: str = Field(max_length=16000, pattern=r"^[^\x00]*$")
    mission_rank: Literal["D", "C", "B", "A", "S"]
    max_participants: int = Field(gt=0, le=1000)


class MissionEdit(MissionBriefing):
    """Bind briefing edits to the version shown to the administrator."""

    revision: int = Field(gt=0, lt=2**63)


class MissionCreate(MissionBriefing):
    """Capture a complete mission and a stable key for retrying its submission."""

    village_id: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")] | None
    mission_kind: Literal["ordinary", "event"]
    submission_key: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]
    notification_village_ids: list[Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]] = Field(
        default_factory=list, max_length=50
    )


@router.get("/missions/create-options")
async def mission_create_options(request: Request, response: Response, telegram_id: PlayerIdentity):
    """List the mission scopes available to the authenticated administrator."""
    services = request.app.state.runtime.services
    actor = await services.identity.get_actor(telegram_id=telegram_id)
    if not (actor.is_superadmin or actor.admin_village_ids):
        raise AccessDeniedError(actor.user_id, "missions")
    villages = await services.catalogs.search_entries(telegram_id=telegram_id, kind="village", limit=50)
    response.headers.update(PRIVATE)
    return {
        "villages": [
            {"id": str(row["village_id"]), "name": row["name"]}
            for row in villages
            if actor.is_superadmin or row["village_id"] in actor.admin_village_ids
        ],
        "global": actor.is_superadmin,
        "kinds": KINDS,
    }


@router.post("/missions", status_code=201)
async def create_mission(request: Request, response: Response, telegram_id: PlayerIdentity):
    """Create one planned mission directly from the admin form."""
    command = await read_json_model(request, MissionCreate, maximum=100000, invalid="Проверьте поля миссии.")
    fields = command.model_dump(exclude_unset=True)
    if command.village_id is not None:
        fields["village_id"] = int(command.village_id)
        if fields["village_id"] >= 2**63:
            raise HTTPException(422, "Выберите деревню из списка.", headers=PRIVATE)
    if "notification_village_ids" in fields:
        audience = [int(value) for value in command.notification_village_ids]
        if any(value >= 2**63 for value in audience):
            raise HTTPException(422, "Выберите деревни для уведомления из списка.", headers=PRIVATE)
        fields["notification_village_ids"] = audience
    mission = await request.app.state.runtime.services.missions.create_mission(telegram_id=telegram_id, **fields)
    response.headers.update(PRIVATE)
    return {"id": str(mission.mission_id)}


MissionCount = Annotated[int, Field(strict=True, ge=0, lt=2**31)]


class VillageMissionCounts(BaseModel):
    """Keep the original and revised totals together for one rank."""

    model_config = ConfigDict(extra="forbid")
    previous: tuple[MissionCount, MissionCount]
    counts: tuple[MissionCount, MissionCount]


@router.patch("/villages/{village_id}/manage/mission-statistics/{rank}", status_code=204)
async def update_village_mission_counts(
    request: Request,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    rank: Literal["D", "C", "B", "A", "S"],
):
    """Save a manual correction without creating an artificial mission."""
    data = await read_json_model(request, VillageMissionCounts, maximum=4096, invalid="Проверьте счётчики миссий.")
    await request.app.state.runtime.services.missions.set_village_statistics(
        telegram_id=telegram_id, village_id=village_id, mission_rank=rank, **data.model_dump()
    )
    return Response(status_code=204, headers=PRIVATE)


@router.patch("/missions/{mission_id}")
async def change_mission(request: Request, telegram_id: PlayerIdentity, mission_id: RecordId):
    """Save briefing changes through the mission service's role and revision checks."""
    change = await read_json_model(request, MissionEdit, maximum=64000, invalid="Проверьте поля миссии.")
    await request.app.state.runtime.services.missions.edit_mission(
        telegram_id=telegram_id,
        mission_id=mission_id,
        revision=change.revision,
        fields=change.model_dump(exclude={"revision"}),
    )
    return Response(status_code=204, headers=PRIVATE)


@router.delete("/missions/{mission_id}")
async def delete_mission(
    request: Request,
    telegram_id: PlayerIdentity,
    mission_id: RecordId,
    revision: Annotated[int, Query(gt=0, lt=2**63)],
):
    """Remove the selected mission from lists within the administrator's scope."""
    await request.app.state.runtime.services.missions.delete_mission(
        telegram_id=telegram_id, mission_id=mission_id, revision=revision
    )
    return Response(status_code=204, headers=PRIVATE)


class MissionOperation(BaseModel):
    """Validate mission changes made by the management form."""

    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(gt=0, lt=2**63)
    action: Literal["assign", "replace", "remove", "publish", "start", "cancel"]
    character_id: EntityId | None = None
    replacement_id: EntityId | None = None
    audience: Literal["all", "village"] | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)] | None = None

    @model_validator(mode="after")
    def check_fields(self):
        """Require exactly the inputs associated with the selected mission operation."""
        required = {
            "assign": {"character_id"},
            "replace": {"character_id", "replacement_id"},
            "remove": {"character_id"},
            "publish": {"audience"},
            "start": set(),
            "cancel": {"reason"},
        }
        fields = {"character_id", "replacement_id", "audience", "reason"}
        if {key for key in fields if getattr(self, key) is not None} != required[self.action]:
            raise ValueError("Заполните параметры действия.")
        if any(value is not None and int(value) >= 2**63 for value in (self.character_id, self.replacement_id)):
            raise ValueError("Выберите персонажа из списка.")
        return self


class MissionCandidateFilters(BaseModel):
    """Search and paginate mission assignment candidates."""

    q: str = Field(default="", max_length=128)
    offset: int = Field(default=0, ge=0, le=100_000)


@router.get("/missions/{mission_id}/candidates")
async def mission_candidates(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    mission_id: RecordId,
    filters: Annotated[MissionCandidateFilters, Query()],
):
    """Search active candidates in the administrator's scope."""
    rows = await request.app.state.runtime.services.missions.list_assignment_candidates(
        telegram_id=telegram_id, mission_id=mission_id, search=filters.q.strip(), offset=filters.offset
    )
    response.headers.update(PRIVATE)
    return {
        "items": [{"id": str(row["character_id"]), "name": row["name"]} for row in rows],
        "has_more": len(rows) == 10,
    }


@router.post("/missions/{mission_id}/operations")
async def mission_operation(request: Request, telegram_id: PlayerIdentity, mission_id: RecordId):
    """Apply a single mission operation using the reviewed mission revision."""
    command = await read_json_model(request, MissionOperation, maximum=18000, invalid="Проверьте параметры действия.")
    service = request.app.state.runtime.services.missions
    common = {"telegram_id": telegram_id, "mission_id": mission_id, "expected_revision": command.revision}
    if command.action == "publish":
        await service.publish_mission(**common, audience=command.audience)
    elif command.action == "start":
        await service.start_mission(**common)
    elif command.action == "cancel":
        await service.cancel_mission(**common, reason=command.reason)
    else:
        common["character_id"] = int(command.character_id)
        if command.action == "assign":
            await service.assign_participant(**common)
        elif command.action == "remove":
            await service.remove_participant(**common)
        else:
            await service.replace_participant(**common, replacement_character_id=int(command.replacement_id))
    return Response(status_code=204, headers=PRIVATE)


class MissionReport(BaseModel):
    """Keep the outcome, explanation and optional source together."""

    model_config = ConfigDict(extra="forbid", strict=True)
    result: Literal["success", "failure", "mixed"]
    report: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16000)]
    post_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2048)] | None = None
    submission_key: SubmissionKey
    notification_recipients: NotificationRecipients = None


@router.post("/missions/{mission_id}/report")
async def submit_mission_report(
    request: Request, response: Response, telegram_id: PlayerIdentity, mission_id: RecordId
):
    """Submit an administrator's own participant report for queue review."""
    command = await read_json_model(request, MissionReport, maximum=65000, invalid="Проверьте поля отчёта.")
    service = request.app.state.runtime.services.missions
    mission = await service.get_mission(telegram_id=telegram_id, mission_id=mission_id)
    if not mission.can_manage or mission.my_character_id is None:
        raise AccessDeniedError(mission_id, "mission_report")
    result = await service.submit_completion(
        telegram_id=telegram_id,
        mission_id=mission_id,
        character_id=mission.my_character_id,
        **command.model_dump(exclude={"notification_recipients"}),
        recipient_user_ids=recipient_ids(command.notification_recipients),
    )
    response.headers.update(PRIVATE)
    return {"id": str(result.request_id)}
