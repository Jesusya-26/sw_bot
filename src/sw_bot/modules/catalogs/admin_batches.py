"""Persistent, explicitly reviewed and atomically applied catalog import plans."""

import hashlib
import json
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_access import CatalogAdminAccess
from sw_bot.modules.catalogs.admin_batch_parser import parse_batch
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.admin_storage import (
    changes,
    find_names,
    lock_catalog_writes,
    read_entry,
    validate_inventory,
    validate_references,
    write_entry,
)
from sw_bot.modules.catalogs.element_controls import named_control_values
from sw_bot.modules.workflow.storage import add, one, utcnow

# Batch transitions keep actor, plan revision, row, and selected target explicit.
# pylint: disable=too-many-arguments


async def _batch(connection, actor, batch_id, *, lock=False):
    """Load the actor's own catalog batch and optionally lock it for a transition."""
    row = await one(
        connection,
        db.WorkflowDraft,
        db.WorkflowDraft.draft_id == batch_id,
        db.WorkflowDraft.owner_user_id == actor.user_id,
        db.WorkflowDraft.draft_kind == "catalog_batch",
        lock=lock,
    )
    if row is None:
        raise ApplicationValidationError(copy_text("catalogs.admin_batches._batch.text_01"))
    return row


def batch_view(row):
    """Project a saved plan without exposing its owner's internal identity."""
    entries = deepcopy(row["payload"]["entries"])
    summary = {
        operation: sum(item["operation"] == operation for item in entries)
        for operation in ("create", "update", "skip", "conflict", "invalid")
    }
    return {
        "batch_id": row["draft_id"],
        "version": row["revision"],
        "entries": entries,
        "summary": summary,
        "can_apply": not row["is_closed"] and not (summary["conflict"] or summary["invalid"]),
        "source_name": row["payload"]["source_name"],
        "is_applied": row["is_closed"],
        "result": row["payload"].get("result"),
    }


async def stage_row(connection, row):
    """Resolve explicit target IDs while leaving name collisions for human review."""
    row = deepcopy(row)
    row["candidates"] = []
    row["changes"] = []
    if row["issues"]:
        row["operation"] = "invalid"
        return row
    before = None
    try:
        if row["entry_id"] is not None:
            if isinstance(row["entry_id"], bool) or not isinstance(row["entry_id"], int) or row["entry_id"] <= 0:
                raise ApplicationValidationError(copy_text("catalogs.admin_batches.stage_row.text_01"))
            target = await read_entry(connection, row["kind"], row["entry_id"])
            if row["expected_revision"] and target["revision"] != row["expected_revision"]:
                raise ConflictError(copy_text("catalogs.admin_batches.stage_row.text_02"))
            row["expected_revision"] = target["revision"]
            before = target["values"]
            row["operation"] = "update"
        else:
            row["candidates"] = await find_names(connection, row["kind"], row["name"])
            row["operation"] = "conflict" if row["candidates"] else "create"
        resolved_values = await named_control_values(connection, row["kind"], row["values"])
        after = normalize_definition(row["kind"], resolved_values, before=before)
        await validate_references(connection, row["kind"], after, row["entry_id"])
        row["after"] = after
        row["name"] = after["fields"]["name"]
        row["changes"] = changes(before, after)
    except (ApplicationValidationError, ConflictError) as exc:
        row["issues"].append(exc.public_message)
        row["operation"] = "invalid"
    return row


def _check_duplicates(entries):
    """Reject repeated creates by name and repeated updates by identifier within one batch."""
    seen = {}
    for row in entries:
        if row["operation"] not in {"create", "update"}:
            continue
        identity = (row["kind"], row["entry_id"] if row["operation"] == "update" else row["name"].strip().casefold())
        if identity in seen:
            row["operation"] = "invalid"
            row["issues"].append(
                copy_text("catalogs.admin_batches._check_duplicates.text_01", value=seen[identity] + 1)
            )
        else:
            seen[identity] = row["index"]


class CatalogBatchOperations(CatalogAdminAccess):
    """Use the same permissions and write rules as the single-record editor."""

    async def preview_batch(self, *, telegram_id, kind, source_text, source_name="text"):
        """Stage every source row for review while leaving all catalogs unchanged."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            entries = [await stage_row(operation.connection, row) for row in parse_batch(kind, source_text)]
            _check_duplicates(entries)
            payload = {
                "kind": kind,
                "source_text": source_text,
                "source_name": source_name[:256],
                "source_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "entries": entries,
            }
            batch_id = await add(
                operation.connection,
                db.WorkflowDraft,
                owner_user_id=operation.actor.user_id,
                draft_kind="catalog_batch",
                step="staged",
                payload=payload,
            )
            return batch_view(await _batch(operation.connection, operation.actor, batch_id))

    async def get_batch(self, *, telegram_id, batch_id):
        """Read an owned batch plan, including its current decisions and version."""
        async with self._operation(telegram_id) as operation:
            return batch_view(await _batch(operation.connection, operation.actor, batch_id))

    async def get_batch_source(self, *, telegram_id, batch_id):
        """Return the exact staged text, including data not yet mapped to typed fields."""
        async with self._operation(telegram_id) as operation:
            row = await _batch(operation.connection, operation.actor, batch_id)
            return {key: row["payload"][key] for key in ("source_name", "source_text", "source_sha256")}

    async def update_batch_source_row(self, *, telegram_id, batch_id, index, source_record, expected_version):
        """Reparse one explicitly corrected source row while retaining the original source."""
        if not isinstance(source_record, dict):
            raise ApplicationValidationError(
                copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_01")
            )
        async with self._operation(telegram_id, lock_user=True) as operation:
            row = await _batch(operation.connection, operation.actor, batch_id, lock=True)
            if row["is_closed"] or row["revision"] != expected_version:
                raise ConflictError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_02")
                )
            payload = deepcopy(row["payload"])
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(payload["entries"]):
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_03")
                )
            old = payload["entries"][index]
            try:
                encoded = json.dumps([source_record], ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_04")
                ) from exc
            entry = parse_batch(payload["kind"], encoded)[0]
            entry["index"] = index
            entry["corrected_source_record"] = deepcopy(source_record)
            entry["source_record"] = deepcopy(old["source_record"])
            if "entry_id" not in source_record and old["entry_id"] is not None:
                entry["entry_id"] = old["entry_id"]
                entry["expected_revision"] = old["expected_revision"]
            payload["entries"][index] = await stage_row(operation.connection, entry)
            _check_duplicates(payload["entries"])
            await operation.connection.execute(
                sa.update(db.WorkflowDraft)
                .where(db.WorkflowDraft.draft_id == batch_id)
                .values(payload=payload, revision=row["revision"] + 1, updated_at=utcnow())
            )
            return batch_view(await _batch(operation.connection, operation.actor, batch_id))

    async def latest_batches(self, *, telegram_id, limit=5):
        """Resume open source imports after a restart or a different bot dialog."""
        async with self._operation(telegram_id) as operation:
            rows = (
                await operation.connection.execute(
                    sa.select(db.WorkflowDraft)
                    .where(
                        db.WorkflowDraft.owner_user_id == operation.actor.user_id,
                        db.WorkflowDraft.draft_kind == "catalog_batch",
                        db.WorkflowDraft.is_closed.is_(False),
                    )
                    .order_by(db.WorkflowDraft.draft_id.desc())
                    .limit(min(10, max(1, limit)))
                )
            ).mappings()
            return [batch_view(row) for row in rows]

    async def update_batch_entry(self, *, telegram_id, batch_id, index, values, expected_version):
        """Stage a row correction without prematurely changing the shared catalog."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            row = await _batch(operation.connection, operation.actor, batch_id, lock=True)
            if row["is_closed"] or row["revision"] != expected_version:
                raise ConflictError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_02")
                )
            payload = deepcopy(row["payload"])
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(payload["entries"]):
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_03")
                )
            entry = payload["entries"][index]
            entry["values"] = deepcopy(values)
            entry["name"] = str(values.get("fields", {}).get("name") or entry["name"])
            entry["issues"] = []
            payload["entries"][index] = await stage_row(operation.connection, entry)
            _check_duplicates(payload["entries"])
            await operation.connection.execute(
                sa.update(db.WorkflowDraft)
                .where(db.WorkflowDraft.draft_id == batch_id)
                .values(payload=payload, revision=row["revision"] + 1, updated_at=utcnow())
            )
            return batch_view(await _batch(operation.connection, operation.actor, batch_id))

    async def choose_batch_entry(
        self, *, telegram_id, batch_id, index, operation, entry_id=None, expected_version, expected_target_revision=None
    ):
        """Re-stage a conflicting row against the target explicitly chosen by the administrator."""
        async with self._operation(telegram_id, lock_user=True) as context:
            row = await _batch(context.connection, context.actor, batch_id, lock=True)
            if row["is_closed"] or row["revision"] != expected_version:
                raise ConflictError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_02")
                )
            payload = deepcopy(row["payload"])
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(payload["entries"]):
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.update_batch_source_row.text_03")
                )
            entry = payload["entries"][index]
            if operation == "skip":
                entry["operation"] = "skip"
                entry["issues"] = []
            elif operation in {"update", "create"}:
                if operation == "update" and expected_target_revision is not None:
                    target = await read_entry(context.connection, entry["kind"], entry_id, lock=True)
                    if target["revision"] != expected_target_revision:
                        raise ConflictError(
                            copy_text("catalogs.admin_batches.CatalogBatchOperations.choose_batch_entry.text_03")
                        )
                entry["entry_id"] = entry_id if operation == "update" else None
                if operation == "update" and entry_id is None:
                    raise ApplicationValidationError(
                        copy_text("catalogs.admin_batches.CatalogBatchOperations.choose_batch_entry.text_04")
                    )
                entry["expected_revision"] = expected_target_revision if operation == "update" else None
                entry["issues"] = []
                entry = await stage_row(context.connection, entry)
                if operation == "create" and entry["operation"] == "conflict":
                    raise ConflictError(
                        copy_text("catalogs.admin_batches.CatalogBatchOperations.choose_batch_entry.text_05")
                    )
                payload["entries"][index] = entry
            else:
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.choose_batch_entry.text_06")
                )
            _check_duplicates(payload["entries"])
            await context.connection.execute(
                sa.update(db.WorkflowDraft)
                .where(db.WorkflowDraft.draft_id == batch_id)
                .values(payload=payload, revision=row["revision"] + 1, updated_at=utcnow())
            )
            return batch_view(await _batch(context.connection, context.actor, batch_id))

    async def apply_batch(self, *, telegram_id, batch_id, expected_version):
        """Apply all confirmed rows atomically and return the same result on retry."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            await lock_catalog_writes(operation.connection)
            row = await _batch(operation.connection, operation.actor, batch_id, lock=True)
            if row["is_closed"]:
                return deepcopy(row["payload"]["result"])
            if row["revision"] != expected_version:
                raise ConflictError(copy_text("catalogs.admin_batches.CatalogBatchOperations.apply_batch.text_01"))
            if not batch_view(row)["can_apply"]:
                raise ApplicationValidationError(
                    copy_text("catalogs.admin_batches.CatalogBatchOperations.apply_batch.text_02")
                )
            result = {"created": 0, "updated": 0, "skipped": 0, "entries": []}
            for entry in row["payload"]["entries"]:
                action = entry["operation"]
                if action == "skip":
                    result["skipped"] += 1
                    continue
                existing = (
                    await read_entry(operation.connection, entry["kind"], entry["entry_id"], lock=True)
                    if action == "update"
                    else None
                )
                if existing and existing["revision"] != entry["expected_revision"]:
                    raise ConflictError(
                        copy_text(
                            "catalogs.admin_batches.CatalogBatchOperations.apply_batch.text_03", name=entry["name"]
                        )
                    )
                supplied = entry["values"] if existing else entry["after"]
                supplied = await named_control_values(operation.connection, entry["kind"], supplied)
                values = normalize_definition(entry["kind"], supplied, before=existing["values"] if existing else None)
                saved = await write_entry(
                    operation.connection,
                    operation.actor,
                    entry["kind"],
                    values,
                    entry_id=entry["entry_id"],
                    expected_revision=entry["expected_revision"],
                    batch_id=batch_id,
                )
                result["created" if action == "create" else "updated"] += 1
                result["entries"].append({"kind": saved["kind"], "entry_id": saved["entry_id"], "name": saved["name"]})
            await validate_inventory(operation.connection)
            payload = {**deepcopy(row["payload"]), "result": result}
            await operation.connection.execute(
                sa.update(db.WorkflowDraft)
                .where(db.WorkflowDraft.draft_id == batch_id)
                .values(
                    payload=payload, is_closed=True, step="applied", revision=row["revision"] + 1, updated_at=utcnow()
                )
            )
            return result
