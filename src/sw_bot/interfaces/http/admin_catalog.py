"""Edit shared catalog definitions through the superadmin application service."""

import hmac
import json
import os
import re
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.http.admin_feature_catalog import router as feature_router
from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE
from sw_bot.modules.catalogs.admin_contract import field_specs, uses_legacy_capacity
from sw_bot.modules.catalogs.admin_listing import FILTER_FIELDS
from sw_bot.modules.catalogs.reference_labels import reference_labels
from sw_bot.modules.catalogs.service import CATALOGS
from sw_bot.modules.catalogs.stage_text import parse_stage_text
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_TYPES

router = APIRouter(prefix="/app/admin/catalog", include_in_schema=False)
router.include_router(feature_router)
Kind = Literal["item", "combat", "social", "clan", "element"]
Id = Annotated[int, Path(gt=0, lt=2**63)]
IdText = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
Fingerprint = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Search = Annotated[str, Query(max_length=256)]
Filter = Annotated[str, Query(min_length=1, max_length=32)]
Sort = Literal["default", "name-asc", "name-desc", "rank-asc", "rank-desc", "classification"]
TextValue = Annotated[str, StringConstraints(max_length=100_000)]


class StageDraft(BaseModel):
    """Keep each stage as a separate title and description in the web form."""

    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    description: TextValue


class CatalogDeletion(BaseModel):
    """Carry the versions confirmed by the administrator."""

    revision: Fingerprint
    impact_revision: Fingerprint | None = None


FieldValue = (
    TextValue
    | bool
    | dict[str, int]
    | Annotated[list[StageDraft], Field(max_length=500)]
    | Annotated[list[str], Field(max_length=500)]
    | None
)
PAGE_SIZE = 12
MAX_PATCH_BYTES = 512_000
ITEM_EDITOR_HIDDEN = {
    "fields.is_active",
    "container_profile.compartment_count",
    "puppet_component_profile.requires_matching_body_material",
    "puppet_component_profile.units_per_installation",
    "puppet_component_profile.projectile_speed",
    "puppet_component_profile.max_per_puppet",
    "puppet_component_profile.armor_points",
}
ACCESS_FIELDS = {
    "fields.clan_id",
    "fields.required_element_id",
    "fields.owner_character_id",
    "fields.chakra_control_stat_id",
}


class CatalogPatch(BaseModel):
    """Carry only the changed values, optional profile toggles, and base revision."""

    model_config = ConfigDict(extra="forbid", strict=True)
    entry_id: IdText | None = None
    expected_revision: Fingerprint | None = None
    copy_from: IdText | None = None
    copy_revision: Fingerprint | None = None
    confirm_access: Literal[True] | None = None
    values: dict[str, dict[str, FieldValue] | None]

    @model_validator(mode="after")
    def check_target(self):
        """Require the fingerprint for every edit of an existing definition."""
        if (self.entry_id is None) != (self.expected_revision is None):
            raise ValueError("An edit requires its original revision.")
        if self.entry_id is not None and int(self.entry_id) >= 2**63:
            raise ValueError("Invalid entry ID.")
        if (self.copy_from is None) != (self.copy_revision is None) or (
            self.copy_from is not None and (self.entry_id is not None or int(self.copy_from) >= 2**63)
        ):
            raise ValueError("A copy requires an original entry revision.")
        return self


class ReviewedCatalogPatch(CatalogPatch):
    """Bind the final write to the patch that produced the displayed differences."""

    review: Fingerprint


async def _read_patch(request, model):
    """Bound the request body before parsing fields and optional profile values."""
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > MAX_PATCH_BYTES:
            raise HTTPException(413, "Слишком много данных для одной записи.")
        buffer.extend(chunk)
    try:
        return model.model_validate_json(buffer)
    except ValidationError:
        raise HTTPException(422, "Проверь поля и размер записи.") from None


def _services(request):
    """Use the application services bound to this API runtime."""
    return request.app.state.runtime.services


async def _editor_specs(admin, telegram_id, kind):
    """Project editable fields for the Mini App, preserving the Telegram controls."""
    specs = await admin.describe_fields(telegram_id=telegram_id, kind=kind)
    if kind == "item":
        specs = [spec for spec in specs if spec["path"] not in ITEM_EDITOR_HIDDEN]
        slot_path = "puppet_component_profile.slot_cost"
        slot = next(spec for spec in field_specs("item", include_internal=True) if spec["path"] == slot_path)
        component_kind = next(
            index for index, spec in enumerate(specs) if spec["path"] == "puppet_component_profile.component_kind"
        )
        specs.insert(component_kind + 1, {**slot, "label": "Количество слотов"})
    elif kind == "combat":
        specs = [spec for spec in specs if spec["path"] != "fields.author_character_id"]
    for spec in specs:
        if spec["path"] == "fields.sealing_size_class":
            spec["label"] = "Размер"
            spec.pop("help", None)
        elif spec["path"] == "puppet_component_profile.requires_component_template_id":
            spec["label"] = "Необходимый компонент"
        elif kind == "social" and spec["path"] in ACCESS_FIELDS:
            spec["group"] = "Доступ к изучению"
    return specs


def _presets(kind, specs):
    """Build starting drafts from the same classification choices as the form."""
    by_path = {spec["path"]: spec["choices"] for spec in specs}
    if kind == "combat":
        presets = []
        for choice in by_path["fields.technique_type"]:
            value = choice["value"]
            presets.append({"id": value, "label": choice["label"], "values": {"fields": {"technique_type": value}}})
        for choice in by_path["fields.technique_subtype"]:
            value = choice["value"]
            fields = {"technique_type": SUBTYPE_TYPES[value], "technique_subtype": value}
            presets.append({"id": value, "label": choice["label"], "values": {"fields": fields}})
        return presets
    if kind != "item":
        return []
    presets = []
    for choice in by_path["fields.category"]:
        category = choice["value"]
        values = {"fields": {"category": category, "catalog_kind": "standard"}}
        if category in {"armor", "clothing"}:
            values["fields"].update(is_wearable=True, equipment_group="armor" if category == "armor" else "outfit")
        if category == "container":
            values["fields"]["is_container"] = True
            values["container_profile"] = {"storage_kind": "physical"}
        presets.append({"id": category, "label": choice["label"], "values": values})
    presets.extend(
        [
            {
                "id": "sealing-carrier",
                "label": "Носитель для запечатывания",
                "values": {
                    "fields": {"category": "scroll", "catalog_kind": "standard", "is_container": True},
                    "container_profile": {"storage_kind": "sealing"},
                },
            },
            {
                "id": "puppet-component",
                "label": "Компонент марионетки",
                "values": {
                    "fields": {"category": "tool", "catalog_kind": "standard"},
                    "puppet_component_profile": {"component_kind": "other", "slot_cost": "1"},
                },
            },
        ]
    )
    return presets


def _display_value(spec, value):
    """Preserve exact identifiers and keep stage metadata out of the browser."""
    if spec["type"] == "stage_text":
        return [{key: stage[key] for key in ("code", "name", "description")} for stage in (value or [])]
    if value is not None and spec["type"] in {"reference", "integer"}:
        return str(value)
    return value


def _entry(row, specs):
    """Project only the fields the service declares for a catalog editor."""
    values = {group: {} if group_values is not None else None for group, group_values in row["values"].items()}
    for spec in specs:
        group, name = spec["path"].split(".", 1)
        group_values = row["values"].get(group)
        if group_values is not None and name in group_values:
            values[group][name] = _display_value(spec, group_values[name])
    fields = row["values"]["fields"]
    if "effective_stat_modifiers" in row:
        values["fields"]["equipped_stat_modifiers"] = row["effective_stat_modifiers"]
    legacy_capacity = uses_legacy_capacity(row["values"].get("container_profile"))
    if legacy_capacity:
        values["fields"]["capacity"] = None
    return {
        "entry_id": str(row["entry_id"]),
        "name": row["name"],
        "revision": row["revision"],
        "usage_count": row["usage_count"],
        "values": values,
        "automatic_activation": row["kind"] == "combat" and fields.get("activation_cost_override") is None,
        "access_pending": row["kind"] in {"combat", "social"} and not fields.get("access_reviewed"),
        "legacy_capacity": legacy_capacity,
    }


def _patch_values(kind, patch, specs, previous):
    """Translate readable form input using the current field allowlist."""
    by_path = {spec["path"]: spec for spec in specs if not spec["readonly"]}
    profiles = {"container_profile", "puppet_component_profile"} if kind == "item" else set()
    result = {}
    for group, fields in patch.values.items():
        if group not in {"fields", *profiles} or (fields is None and group not in profiles):
            raise HTTPException(422, "Эту группу полей нельзя изменить.")
        result[group] = (
            None
            if fields is None
            else {
                name: _convert_field(by_path.get(f"{group}.{name}"), value, (previous.get(group) or {}).get(name))
                for name, value in fields.items()
            }
        )
    return result


# pylint: disable-next=too-many-return-statements,too-many-branches
def _convert_field(spec, value, previous):
    """Convert a form value to the contract expected by catalog administration."""
    if spec is None:
        raise HTTPException(422, "Это поле нельзя изменить в редакторе каталога.")
    field_type = spec["type"]
    if field_type not in {
        "text",
        "enum",
        "boolean",
        "reference",
        "integer",
        "decimal",
        "equipment_stats",
        "stage_text",
        "owner_users",
    }:
        raise HTTPException(422, "Измени это поле в основном меню управления.")
    if value is None:
        return None
    if field_type == "stage_text" and isinstance(value, list):
        known = {stage["code"]: stage for stage in previous or []}
        return [{**known.get(stage.code, {}), **stage.model_dump()} for stage in value]
    if field_type == "owner_users":
        if not isinstance(value, list) or any(
            not isinstance(user_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", user_id) for user_id in value
        ):
            raise HTTPException(422, "Выберите владельцев из списка.")
        return value
    expected_type = {"boolean": bool, "equipment_stats": dict}.get(field_type, str)
    if not isinstance(value, expected_type):
        raise HTTPException(422, f"Проверь значение поля «{spec['label']}».")
    if field_type == "stage_text":
        try:
            return parse_stage_text(value, previous)
        except ValueError as exc:
            raise HTTPException(422, f"{spec['label']}. {exc}") from None
    if field_type == "reference":
        if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) >= 2**63:
            raise HTTPException(422, f"Выбери значение поля «{spec['label']}» из списка.")
        return int(value)
    if field_type == "decimal":
        return value.strip().replace(",", ".")
    if (
        field_type == "integer"
        and spec["choices"]
        and not any(str(choice["value"]) == value for choice in spec["choices"])
    ):
        raise HTTPException(422, f"Выбери значение поля «{spec['label']}» из списка.")
    if field_type == "enum" and spec["choices"] and not any(choice["value"] == value for choice in spec["choices"]):
        raise HTTPException(422, f"Выбери значение поля «{spec['label']}» из списка.")
    return value


async def _copy_values(admin, telegram_id, kind, patch, values):
    """Start from the reviewed source snapshot and apply the new draft's edits."""
    if kind not in {"item", "combat"}:
        raise HTTPException(422, "Копирование доступно для предметов и боевых техник.")
    original = await admin.get_entry(telegram_id=telegram_id, kind=kind, entry_id=int(patch.copy_from))
    if original["revision"] != patch.copy_revision:
        raise ConflictError("Исходная запись изменилась. Создайте копию заново.")
    copied = original["values"]
    copied["fields"].pop("name", None)
    copied["fields"].pop("code", None)
    if kind == "item":
        copied["fields"].pop("is_active", None)
        copied["fields"]["equipped_stat_modifiers"] = original["effective_stat_modifiers"]
        if uses_legacy_capacity(copied.get("container_profile")):
            copied["fields"]["capacity"] = None
    for group, fields in values.items():
        copied[group] = None if fields is None else {**(copied.get(group) or {}), **fields}
    if kind == "combat":
        for cost in ("activation", "maintenance"):
            name = f"{cost}_chakra_cost"
            if name in values.get("fields", {}):
                copied["fields"][f"{cost}_cost_override"] = values["fields"][name]
    return copied


async def _prepare(request, telegram_id, kind, patch):
    """Recheck the actor and retain stage metadata from the same base revision."""
    admin = _services(request).catalog_admin
    specs = await _editor_specs(admin, telegram_id, kind)
    entry_id = int(patch.entry_id) if patch.entry_id is not None else None
    previous = {}
    if entry_id is not None and "stages" in (patch.values.get("fields") or {}):
        row = await admin.get_entry(telegram_id=telegram_id, kind=kind, entry_id=entry_id)
        if row["revision"] != patch.expected_revision:
            raise ConflictError("Запись изменилась. Заново открой её перед сохранением.")
        previous = row["values"]
    values = _patch_values(kind, patch, specs, previous)
    if patch.copy_from is not None:
        values = await _copy_values(admin, telegram_id, kind, patch, values)
    if patch.confirm_access and kind not in {"combat", "social"}:
        raise HTTPException(422, "Подтверждение условий доступно только для техник.")
    if kind in {"combat", "social"} and (patch.confirm_access or entry_id is None and patch.copy_from is None):
        values.setdefault("fields", {})["access_reviewed"] = True
    return (
        admin,
        specs,
        {
            "telegram_id": telegram_id,
            "kind": kind,
            "entry_id": entry_id,
            "expected_revision": patch.expected_revision,
            "values": values,
        },
    )


def _review_signature(telegram_id, kind, payload):
    """Sign the reviewed allowlisted values without storing form state on the server."""
    secret = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not secret:
        raise HTTPException(503, "Сессия редактора недоступна.")
    key = hmac.digest(b"ShinobiWayCatalogReview/v1", secret.encode(), "sha256")
    data = json.dumps([telegram_id, kind, payload], sort_keys=True, ensure_ascii=False).encode()
    return hmac.digest(key, data, "sha256").hex()


@router.get("")
async def catalog_page():
    """Serve the data-free browser shell before Telegram authenticates an actor."""
    return mini_app_page("admin-catalog.html")


@router.get("/{kind}/fields")
async def catalog_fields(request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind):
    """Describe the catalog's allowed editor fields for a superadministrator."""
    response.headers.update(PRIVATE)
    specs = await _editor_specs(_services(request).catalog_admin, telegram_id, kind)
    return {
        "listing": _listing_options(kind, specs),
        "presets": _presets(kind, specs),
        "fields": [
            (
                {**spec, "choices": [{**choice, "value": str(choice["value"])} for choice in spec["choices"]]}
                if spec["type"] == "reference"
                else spec
            )
            for spec in specs
        ],
    }


def _listing_options(kind, specs):
    """Share definition labels and permissible filter choices with the list."""
    fields = {spec["path"]: spec for spec in specs}
    filters = []
    for key, field in FILTER_FIELDS[kind].items():
        spec = fields[f"fields.{field}"]
        choices = list(spec["choices"])
        if spec["nullable"]:
            choices.append({"value": "unset", "label": "Не указано"})
        filters.append({"key": key, "label": spec["label"], "choices": choices})
    if "fields.is_active" in fields or kind in {"item", "element"}:
        filters.append(
            {
                "key": "activity",
                "label": "Активность",
                "choices": [
                    {"value": "active", "label": "Активные"},
                    {"value": "inactive", "label": "Неактивные"},
                    {"value": "all", "label": "Все записи"},
                ],
            }
        )
    sorts = [("name-asc", "Название от А до Я"), ("name-desc", "Название от Я до А")]
    if kind == "combat":
        sorts = [("default", "Ранг от E до S"), ("rank-desc", "Ранг от S до E"), *sorts]
    sorts.append(("classification", "По виду"))
    return {"filters": filters, "sorts": [{"value": value, "label": label} for value, label in sorts]}


@router.get("/{kind}/entries")
# pylint: disable-next=too-many-arguments
async def catalog_entries(
    request: Request,
    response: Response,
    telegram_id: PlayerIdentity,
    kind: Kind,
    *,
    query: Search = "",
    offset: Annotated[int, Query(ge=0, lt=2**31)] = 0,
    sort: Sort = "default",
    rank: Filter | None = None,
    classification: Filter | None = None,
    category: Filter | None = None,
    activity: Literal["active", "inactive", "all"] = "active",
):
    """Return one page of names, with identifiers serialized without precision loss."""
    response.headers.update(PRIVATE)
    result = await _services(request).catalog_admin.list_entries(
        telegram_id=telegram_id,
        kind=kind,
        query=query,
        offset=offset,
        limit=PAGE_SIZE,
        sort=sort,
        filters={
            key: value
            for key, value in {"rank": rank, "classification": classification, "category": category}.items()
            if value is not None
        },
        activity=activity,
    )
    entries = [{**row, "entry_id": str(row["entry_id"])} for row in result["entries"]]
    return {"entries": entries, "has_more": result["has_more"], "page_size": PAGE_SIZE}


def _names(rows, key):
    """Expose names and stable references without returning the underlying rows."""
    return [{"entry_id": str(row[key]), "name": row["name"]} for row in rows]


@router.get("/{kind}/entries/{entry_id}")
async def catalog_entry(request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind, entry_id: Id):
    """Read the selected definition, revision, and count of existing references."""
    response.headers.update(PRIVATE)
    services = _services(request)
    specs = await _editor_specs(services.catalog_admin, telegram_id, kind)
    row = await services.catalog_admin.get_entry(telegram_id=telegram_id, kind=kind, entry_id=entry_id)
    result = _entry(row, specs)
    result["reference_labels"] = await _reference_labels(services.catalogs, telegram_id, specs, result["values"])
    return result


@router.get("/{kind}/entries/{entry_id}/dependencies")
async def catalog_deletion_dependencies(
    request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind, entry_id: Id
):
    """List current references so an administrator can decide how to replace or remove an entry."""
    response.headers.update(PRIVATE)
    return await _services(request).catalog_admin.deletion_dependencies(
        telegram_id=telegram_id, kind=kind, entry_id=entry_id
    )


@router.delete("/{kind}/entries/{entry_id}", status_code=204)
async def catalog_delete(
    request: Request,
    telegram_id: PlayerIdentity,
    kind: Kind,
    entry_id: Id,
    confirmation: Annotated[CatalogDeletion, Query()],
):
    """Remove only the revision the administrator explicitly confirmed."""
    await _services(request).catalog_admin.delete_entry(
        telegram_id=telegram_id,
        kind=kind,
        entry_id=entry_id,
        expected_revision=confirmation.revision,
        impact_revision=confirmation.impact_revision,
    )
    return Response(status_code=204, headers=PRIVATE)


async def _reference_labels(catalogs, telegram_id, specs, values):
    """Display existing references through the same visibility checks as the lookup."""
    labels = await reference_labels(catalogs, telegram_id, specs, values)
    types = {spec["path"]: spec["type"] for spec in specs}
    return {
        path: names if types.get(path) == "owner_users" else next(iter(names.values()))
        for path, names in labels.items()
    }


def _review_access(specs, labels, fields):
    """Show each restriction even when its value matches the previous definition."""
    review = []
    for spec in specs:
        path = spec["path"]
        if path in ACCESS_FIELDS:
            reference = fields.get(path.removeprefix("fields."))
            value = (
                "Без ограничения"
                if reference is None
                else labels.get(path, {}).get(str(reference), "Название недоступно")
            )
            review.append({"label": spec["label"], "value": value})
    return review


@router.get("/{kind}/references/{field_path}")
# pylint: disable-next=too-many-arguments
async def catalog_references(
    request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind, field_path: str, *, query: Search
):
    """Find real reference targets via the bot's visibility-aware catalog lookup."""
    response.headers.update(PRIVATE)
    services = _services(request)
    specs = await _editor_specs(services.catalog_admin, telegram_id, kind)
    reference = next((spec["reference_kind"] for spec in specs if spec["path"] == field_path), None)
    if reference is None or not query.strip():
        return {"entries": []}
    rows = await services.catalogs.search_entries(telegram_id=telegram_id, kind=reference, query=query, limit=8)
    return {"entries": _names(rows, "user_id" if reference == "item_owner" else CATALOGS[reference][1])}


@router.post("/{kind}/preview")
async def catalog_preview(request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind):
    """Validate and describe an exact write without mutating the catalog."""
    patch = await _read_patch(request, CatalogPatch)
    admin, specs, arguments = await _prepare(request, telegram_id, kind, patch)
    preview = await admin.preview_entry(**arguments)
    response.headers.update(PRIVATE)
    by_path = {spec["path"]: spec for spec in specs}
    labels = await reference_labels(
        _services(request).catalogs, telegram_id, specs, preview["before"], preview["after"]
    )
    differences = [
        {
            "path": item["path"],
            **{side: _display_value(by_path[item["path"]], item[side]) for side in ("before", "after")},
            **{
                f"{side}_label": labels.get(item["path"], {}).get(str(item[side]))
                for side in ("before", "after")
                if by_path[item["path"]].get("reference_kind")
            },
        }
        for item in preview["changes"]
        if item["path"] in by_path
    ]
    reviewed = None
    if not preview["issues"]:
        confirmed = patch.model_dump()
        if patch.entry_id is None and "code" in preview["after"]["fields"]:
            confirmed["values"].setdefault("fields", {})["code"] = preview["after"]["fields"]["code"]
        reviewed = {**confirmed, "review": _review_signature(telegram_id, kind, confirmed)}
    access = []
    if (
        reviewed
        and kind in {"combat", "social"}
        and (patch.confirm_access or not preview["after"]["fields"].get("access_reviewed"))
    ):
        access = _review_access(specs, labels, preview["after"]["fields"])
    return {
        "changes": differences,
        "access": access,
        "issues": preview["issues"],
        "usage_count": preview["usage_count"],
        "reviewed": reviewed,
    }


@router.post("/{kind}/save")
async def catalog_save(request: Request, response: Response, telegram_id: PlayerIdentity, kind: Kind):
    """Commit the reviewed definition using the application's transaction and audit."""
    patch = await _read_patch(request, ReviewedCatalogPatch)
    admin, specs, arguments = await _prepare(request, telegram_id, kind, patch)
    expected = _review_signature(telegram_id, kind, patch.model_dump(exclude={"review"}))
    if not hmac.compare_digest(patch.review, expected):
        raise HTTPException(409, "Проверь изменения перед сохранением ещё раз.")
    row = await admin.save_entry(**arguments)
    response.headers.update(PRIVATE)
    result = _entry(row, specs)
    result["reference_labels"] = await _reference_labels(
        _services(request).catalogs, telegram_id, specs, result["values"]
    )
    return result
