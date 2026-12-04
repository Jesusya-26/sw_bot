"""Serve village administration directly through structured web forms."""

# Typed scope, authentication and route parameters are intentionally explicit.
# pylint: disable=too-many-arguments,too-many-positional-arguments

from typing import Annotated, Literal
from urllib.parse import quote, unquote

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_attachments import attachment_summary
from sw_bot.interfaces.http.web_delivery import deliver_dossier_document
from sw_bot.interfaces.http.web_http import PRIVATE, RecordId, read_json_model, read_upload
from sw_bot.modules.villages.administration_fields import FIELDS
from sw_bot.shared.errors.common import AccessDeniedError, EntityNotFoundById

router = APIRouter(prefix="/app/admin/villages", include_in_schema=False)
EditSection = Literal["profile", "buildings", "teams", "organizations", "documents", "treasury", "awareness"]
ListSection = Literal[
    "buildings", "teams", "organizations", "documents", "treasury", "awareness", "shinobi", "map", "missions"
]
Cursor = Annotated[int, Query(ge=0, lt=2**31)]
EntryId = Annotated[int | None, Query(gt=0, lt=2**63)]
Search = Annotated[str, Query(max_length=100)]
_WIDE_INTEGERS = {
    "entry_id",
    "target_village_id",
    "building_type_id",
    "character_id",
    "budget_ryo",
    "amount_ryo",
    "balance_before_ryo",
    "balance_after_ryo",
    "id",
}


class VillageChange(BaseModel):
    """Bind the allowlisted form patch to the version the administrator opened."""

    model_config = ConfigDict(extra="forbid")
    values: dict
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]*$")
    submission_key: str = Field(min_length=1, max_length=96)


def _services(request):
    """Resolve the services from the current web runtime."""
    return request.app.state.runtime.services


def _wire(value, key=""):
    """Keep 64-bit identifiers and exact treasury amounts intact in JavaScript."""
    if key in _WIDE_INTEGERS and isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, dict):
        return {field: _wire(item, key if field in {"before", "after"} else field) for field, item in value.items()}
    if isinstance(value, list):
        return [_wire(item) for item in value]
    return value


def _integer(value):
    """Convert bounded decimal strings, leaving other values to domain validation."""
    if (
        isinstance(value, str)
        and len(value) <= 20
        and value.removeprefix("-").isascii()
        and value.removeprefix("-").isdecimal()
    ):
        return int(value)
    return value


def _patch(section, values):
    """Decode identifier and balance fields without coercing ordinary inputs."""
    result = dict(values)
    for field in result.keys() & _WIDE_INTEGERS:
        if field in FIELDS[section]:
            result[field] = _integer(result[field])
    members = result.get("members")
    if isinstance(members, list):
        result["members"] = [
            (
                {**member, "character_id": _integer(member["character_id"])}
                if isinstance(member, dict) and "character_id" in member
                else member
            )
            for member in members
        ]
    return result


@router.get("/{village_id}/manage")
async def management_options(request: Request, response: Response, telegram_id: PlayerIdentity, village_id: RecordId):
    """List the management areas available for a particular village."""
    data = (await _services(request).villages.get_admin_details(telegram_id=telegram_id, village_id=village_id)).data
    sections = ["profile", "shinobi", "teams", "organizations", "documents", "missions", "map"]
    if data["buildings_enabled"]:
        sections.append("buildings")
    if data["budget_enabled"]:
        sections.append("treasury")
    if data["code"] != "suna":
        sections.append("awareness")
    response.headers.update(PRIVATE)
    return {"sections": sections + ["export"]}


@router.get("/{village_id}/manage/entries/{section}")
async def village_entries(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    section: ListSection,
    cursor: Cursor = 0,
    q: Search = "",
):
    """Return records and ledger rows the current village administrator may work with."""
    services = _services(request)
    scope = {"telegram_id": telegram_id, "village_id": village_id}
    response.headers.update(PRIVATE)
    if section == "missions":
        data = (await services.villages.get_admin_details(**scope)).data
        return {
            "items": [
                {key: item[key] for key in ("mission_rank", "success_count", "failure_count")}
                for item in data["mission_statistics"]
            ],
            "next_cursor": None,
        }
    if section in {"treasury", "shinobi", "map"}:
        result = await services.villages.get_section(**scope, section=section, cursor=cursor, limit=25, view="admin")
        return _wire(result)
    if section == "awareness":
        choices = await services.village_admin.list_entries(**scope, section=section, cursor=cursor, limit=25)
        details = (await services.villages.get_admin_details(**scope)).data
        by_id = {entry["target_village_id"]: entry["value"] for entry in details["awareness"]}
        return _wire({**choices, "items": [{**item, "value": by_id.get(item["id"], 0)} for item in choices["items"]]})
    return _wire(await services.village_admin.list_entries(**scope, section=section, cursor=cursor, limit=25, search=q))


@router.get("/{village_id}/manage/choices/{kind}")
async def village_choices(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    kind: Literal["character", "building_type"],
    cursor: Cursor = 0,
):
    """Supply named and authorized choices for village foreign keys and membership."""
    response.headers.update(PRIVATE)
    result = await _services(request).village_admin.list_choices(
        telegram_id=telegram_id, village_id=village_id, kind=kind, cursor=cursor, limit=50
    )
    return _wire(result)


@router.get("/{village_id}/manage/editor/{section}")
async def village_editor(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    section: EditSection,
    entry_id: EntryId = None,
):
    """Open a blank record or the latest version of an existing one."""
    response.headers.update(PRIVATE)
    return _wire(
        await _services(request).village_admin.get_editor(
            telegram_id=telegram_id, village_id=village_id, section=section, entry_id=entry_id
        )
    )


@router.post("/{village_id}/manage/editor/{section}/{action}")
async def submit_village_edit(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    section: EditSection,
    action: Literal["preview", "save"],
    entry_id: EntryId = None,
):
    """Preview or atomically apply the same revision-bound village change."""
    change = await read_json_model(request, VillageChange, maximum=350_000, invalid="Проверьте поля и укажите причину.")
    reason = change.reason.strip()
    if not reason:
        raise HTTPException(422, "Укажите причину изменения.", headers=PRIVATE)
    values = _patch(section, change.values)
    if section == "treasury":
        values["description"] = reason
    context = {
        "telegram_id": telegram_id,
        "village_id": village_id,
        "section": section,
        "entry_id": entry_id,
        "values": values,
        "expected_revision": change.revision,
    }
    service = _services(request).village_admin
    response.headers.update(PRIVATE)
    if action == "preview":
        return _wire(await service.preview_change(**context))
    return _wire(await service.save_change(**context, reason=reason, submission_key=change.submission_key))


async def _building_scope(services, telegram_id, village_id, building_id):
    """Enforce management access for the exact village and building pair."""
    await services.village_admin.get_editor(
        telegram_id=telegram_id, village_id=village_id, section="buildings", entry_id=building_id
    )


@router.get("/{village_id}/manage/buildings/{building_id}/files")
async def building_files(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    building_id: RecordId,
    cursor: Cursor = 0,
):
    """List authorized attachments of the selected building."""
    services = _services(request)
    await _building_scope(services, telegram_id, village_id, building_id)
    page = await services.attachments.list_for_target(
        telegram_id=telegram_id, target_kind="building", target_id=building_id, cursor=cursor
    )
    response.headers.update(PRIVATE)
    return {"items": [attachment_summary(item) for item in page.items], "next_cursor": page.next_cursor}


@router.post("/{village_id}/manage/buildings/{building_id}/files", status_code=201)
async def add_building_file(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    building_id: RecordId,
    name: Annotated[str, Header(alias="X-Attachment-Name", min_length=1, max_length=4096)],
    submission_key: Annotated[str, Header(alias="X-Submission-Key", min_length=1, max_length=96)],
):
    """Upload a file through the standard validation and building authorization."""
    services = _services(request)
    await _building_scope(services, telegram_id, village_id, building_id)
    try:
        filename = unquote(name, errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(422, "Не удалось прочитать имя файла.", headers=PRIVATE) from None
    content = await read_upload(request)
    item = await services.attachments.upload(
        telegram_id=telegram_id,
        target_kind="building",
        target_id=building_id,
        content=content,
        filename=filename,
        submission_key=submission_key,
    )
    response.headers.update(PRIVATE)
    return attachment_summary(item)


async def _file_scope(services, telegram_id, village_id, building_id, attachment_id):
    """Keep attachment selection within the building the administrator opened."""
    await _building_scope(services, telegram_id, village_id, building_id)
    try:
        attachment = await services.attachments.get(telegram_id=telegram_id, attachment_id=attachment_id)
    except (AccessDeniedError, EntityNotFoundById):
        raise EntityNotFoundById(attachment_id, "attachment") from None
    if (attachment.target_kind, attachment.target_id) != ("building", building_id):
        raise EntityNotFoundById(attachment_id, "attachment")


@router.delete("/{village_id}/manage/buildings/{building_id}/files/{attachment_id}")
async def delete_building_file(
    request: Request,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    building_id: RecordId,
    attachment_id: RecordId,
):
    """Remove a file belonging to this building only."""
    services = _services(request)
    await _file_scope(services, telegram_id, village_id, building_id, attachment_id)
    await services.attachments.delete(telegram_id=telegram_id, attachment_id=attachment_id)
    return Response(status_code=204, headers=PRIVATE)


@router.get("/{village_id}/manage/buildings/{building_id}/files/{attachment_id}")
async def download_building_file(
    request: Request,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    building_id: RecordId,
    attachment_id: RecordId,
):
    """Download a building attachment without exposing the storage location."""
    services = _services(request)
    await _file_scope(services, telegram_id, village_id, building_id, attachment_id)
    result = await services.attachments.download(telegram_id=telegram_id, attachment_id=attachment_id)
    filename = quote(result.attachment.file_name, safe="")
    return Response(
        result.content,
        media_type="application/octet-stream",
        headers={**PRIVATE, "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post("/{village_id}/manage/export/{kind}")
async def export_village(
    request: Request,
    telegram_id: PlayerIdentity,
    village_id: RecordId,
    kind: Literal["pdf", "json"],
):
    """Deliver the authorized village snapshot to the administrator's bot chat."""
    document = await _services(request).village_exports.export(
        telegram_id=telegram_id, village_id=village_id, file_format=kind
    )
    await deliver_dossier_document(telegram_id, document.content, document.file_name)
    return Response(status_code=204, headers=PRIVATE)
