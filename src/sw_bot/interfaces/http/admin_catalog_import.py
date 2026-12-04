"""Expose the existing catalog batch workflow through native web controls."""

import hashlib
import hmac
import json
import os
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from sw_bot.interfaces.http.player_access import PlayerIdentity
from sw_bot.interfaces.http.web_assets import mini_app_page
from sw_bot.interfaces.http.web_http import PRIVATE
from sw_bot.modules.catalogs.admin_batch_parser import MAX_SOURCE_BYTES, _native_json, _read_json
from sw_bot.modules.catalogs.admin_contract import field_specs

router = APIRouter(prefix="/app/admin/catalog/import", include_in_schema=False)
Kind = Literal["item", "combat", "social", "clan", "element"]
BatchId = Annotated[int, Path(gt=0, lt=2**63)]
RowIndex = Annotated[int, Path(ge=0, lt=500)]
IdText = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(ge=0, lt=2**31)]
MAX_REQUEST_BYTES = 2 * MAX_SOURCE_BYTES + 4096


class BatchInput(BaseModel):
    """Collect the explicit catalog and source supplied by the administrator."""

    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Kind
    source_text: str = Field(max_length=MAX_SOURCE_BYTES)
    source_name: str = Field(default="Вставленный текст", min_length=1, max_length=256)


class RowDecision(BaseModel):
    """Resolve a row against its current preview version."""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: Version
    operation: Literal["update", "skip", "correct"]
    entry_id: IdText | None = None
    source_json: str | None = Field(default=None, max_length=MAX_SOURCE_BYTES)


class BatchConfirmation(BaseModel):
    """Bind the eventual apply to an exact reviewed version."""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: Version
    digest: Digest
    review: Digest


def _admin(request):
    """Reuse the catalog service's superadmin and owner checks on every call."""
    return request.app.state.runtime.services.catalog_admin


async def _body(request, model, maximum=MAX_REQUEST_BYTES):
    """Bound JSON input before decoding it."""
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise HTTPException(413, "Набор слишком большой. Максимум 2 МБ исходного текста.")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, "Проверьте параметры импорта.") from None


def _canonical(value):
    """Serialize persisted batch data deterministically."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _digest(batch):
    """Fingerprint every staged row of this preview."""
    return hashlib.sha256(_canonical(batch["entries"])).hexdigest()


def _proof(telegram_id, batch_id, version, digest):
    """Sign the reviewed server-side payload for its current Telegram identity."""
    secret = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not secret:
        raise HTTPException(503, "Подтверждение импорта недоступно.")
    key = hmac.digest(b"ShinobiWayCatalogBatch/v1", secret.encode(), "sha256")
    return hmac.new(key, _canonical([telegram_id, batch_id, version, digest]), hashlib.sha256).hexdigest()


def _display(value):
    """Return an unambiguous display value for a changed field."""
    if value is None or isinstance(value, (str, bool)):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _project_row(entry, specs):
    """Build the editable source and readable field diff for one row."""
    source = entry.get("corrected_source_record", entry.get("source_record"))
    return {
        "index": entry["index"],
        "name": entry["name"],
        "operation": entry["operation"],
        "entry_id": str(entry["entry_id"]) if entry["entry_id"] is not None else None,
        "issues": entry["issues"],
        "source_json": json.dumps(source, ensure_ascii=False, indent=2, default=str),
        "candidates": [{"name": item["name"], "id": str(item["entry_id"])} for item in entry["candidates"]],
        "changes": [
            {
                "label": specs.get(change["path"], {}).get("label", change["path"]),
                **({"numeric": True} if specs.get(change["path"], {}).get("type") == "decimal" else {}),
                "before": _display(change["before"]),
                "after": _display(change["after"]),
            }
            for change in entry["changes"]
        ],
    }


def _project(batch, telegram_id):
    """Display exact row decisions and issue an apply proof only for complete previews."""
    kind = batch["entries"][0]["kind"]
    specs = {item["path"]: item for item in field_specs(kind, include_internal=True)}
    confirmation = None
    if batch["can_apply"] and not batch["is_applied"]:
        digest = _digest(batch)
        confirmation = {
            "version": batch["version"],
            "digest": digest,
            "review": _proof(telegram_id, batch["batch_id"], batch["version"], digest),
        }
    return {
        "id": str(batch["batch_id"]),
        "version": batch["version"],
        "kind": kind,
        "name": batch["source_name"],
        "entries": [_project_row(entry, specs) for entry in batch["entries"]],
        "summary": batch["summary"],
        "is_applied": batch["is_applied"],
        "confirmation": confirmation,
    }


@router.get("")
async def import_page():
    """Serve the native catalog batch shell."""
    return mini_app_page("admin-catalog-import.html")


@router.post("/batches")
async def preview(request: Request, telegram_id: PlayerIdentity, response: Response):
    """Stage one source for review without writing catalog records."""
    source = await _body(request, BatchInput)
    if not source.source_text.strip().lstrip("\ufeff").strip():
        raise HTTPException(422, "Добавьте хотя бы одну запись в JSON или CSV.")
    batch = await _admin(request).preview_batch(
        telegram_id=telegram_id, kind=source.kind, source_text=source.source_text, source_name=source.source_name
    )
    response.headers.update(PRIVATE)
    return _project(batch, telegram_id)


@router.get("/batches/{batch_id}")
async def saved_preview(request: Request, telegram_id: PlayerIdentity, batch_id: BatchId, response: Response):
    """Read the latest draft after another editor changes it."""
    batch = await _admin(request).get_batch(telegram_id=telegram_id, batch_id=batch_id)
    response.headers.update(PRIVATE)
    return _project(batch, telegram_id)


def _source_object(source):
    """Read corrected JSON using the catalog parser's number and key checks."""
    value = _read_json(source, preserve_numbers=True)
    if not isinstance(value, dict):
        raise HTTPException(422, "Строка должна быть одним объектом JSON.")
    return _native_json(value)


@router.patch("/batches/{batch_id}/rows/{index}")
# pylint: disable-next=too-many-arguments
async def decide(request: Request, telegram_id: PlayerIdentity, batch_id: BatchId, index: RowIndex, response: Response):
    """Resolve a match, skip a row, or restage a corrected source object."""
    decision = await _body(request, RowDecision)
    admin = _admin(request)
    arguments = {"telegram_id": telegram_id, "batch_id": batch_id, "index": index, "expected_version": decision.version}
    if decision.operation == "correct":
        batch = await admin.update_batch_source_row(**arguments, source_record=_source_object(decision.source_json))
    elif decision.operation == "skip":
        batch = await admin.choose_batch_entry(**arguments, operation="skip")
    else:
        batch = await admin.get_batch(telegram_id=telegram_id, batch_id=batch_id)
        if batch["version"] != decision.version or batch["is_applied"]:
            raise HTTPException(409, "Пакет изменился. Откройте актуальный предпросмотр.")
        if index >= len(batch["entries"]) or decision.entry_id not in {
            str(entry["entry_id"]) for entry in batch["entries"][index]["candidates"]
        }:
            raise HTTPException(422, "Выберите одну из найденных записей.")
        batch = await admin.choose_batch_entry(**arguments, operation="update", entry_id=int(decision.entry_id))
    response.headers.update(PRIVATE)
    return _project(batch, telegram_id)


@router.post("/batches/{batch_id}/apply")
async def apply(request: Request, telegram_id: PlayerIdentity, batch_id: BatchId, response: Response):
    """Apply only an exact, authorized and current reviewed batch."""
    confirmation = await _body(request, BatchConfirmation, maximum=1024)
    expected = _proof(telegram_id, batch_id, confirmation.version, confirmation.digest)
    if not hmac.compare_digest(confirmation.review, expected):
        raise HTTPException(409, "Откройте предпросмотр пакета перед применением.")
    admin = _admin(request)
    batch = await admin.get_batch(telegram_id=telegram_id, batch_id=batch_id)
    if batch["is_applied"]:
        if batch["version"] != confirmation.version + 1:
            raise HTTPException(409, "Эта версия пакета не была применена.")
        result = batch["result"]
    else:
        if batch["version"] != confirmation.version or not batch["can_apply"] or _digest(batch) != confirmation.digest:
            raise HTTPException(409, "Пакет изменился. Откройте актуальный предпросмотр.")
        result = await admin.apply_batch(
            telegram_id=telegram_id, batch_id=batch_id, expected_version=confirmation.version
        )
    response.headers.update(PRIVATE)
    return {key: result[key] for key in ("created", "updated", "skipped")}
