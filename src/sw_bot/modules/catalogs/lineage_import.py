"""Import reviewed clan and genome sources without overwriting definitions by name."""

from collections import Counter
from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.admin_storage import (
    find_names,
    fingerprint,
    lock_catalog_writes,
    read_entry,
    write_entry,
)
from sw_bot.modules.characters.hidden_mechanics import public_definition
from sw_bot.modules.workflow.storage import add, one

VILLAGE_SOURCE_CODES = {"Конохагакуре": "konoha", "Ивагакуре": "iwa", "Сунагакуре": "suna"}


async def _values(connection, entry, *, before=None):
    """Normalize a source entry into editable catalog fields and resolve an unambiguous village."""
    fields = {
        "name": entry["name"],
        "description": entry["description"],
        "bonuses": entry.get("bonuses"),
        "abilities": deepcopy(entry["features"]),
        "source_url": entry["source"]["url"],
        "source_sha256": entry["source"]["content_sha256"],
    }
    if entry["kind"] == "element":
        kind = "element"
        fields.update(
            code=entry["code"],
            kind="kekkei_genkai",
            is_dojutsu=entry.get("is_dojutsu", False),
            has_chakra_control=entry.get(
                "has_chakra_control", not entry.get("is_dojutsu") and entry["code"] != "sakon_ukon"
            ),
            is_active=True,
            stages=deepcopy(entry.get("stages", [])),
        )
    else:
        kind = "clan"
        fields.update(
            affiliation_kind=entry.get("affiliation_kind", "clan"),
            related_elements=deepcopy(entry.get("related_elements", [])),
        )
        # A village name in an article is preserved in the source even if its card does not yet exist.
        if before is None and entry.get("village_name"):
            villages = (
                await connection.execute(sa.select(db.Village.village_id, db.Village.name, db.Village.code))
            ).mappings()
            source_code = VILLAGE_SOURCE_CODES.get(entry["village_name"])
            matches = [
                row["village_id"]
                for row in villages
                if row["name"].casefold() == entry["village_name"].casefold()
                or source_code is not None
                and row["code"] == source_code
            ]
            if len(matches) == 1:
                fields["village_id"] = matches[0]
    return kind, normalize_definition(kind, {"fields": fields}, before=before)


def _validate_bundle(bundle):
    """Reject unsupported schemas, duplicate codes and unresolved source issues."""
    if (
        not isinstance(bundle, dict)
        or bundle.get("schema_version") != 1
        or bundle.get("effect_policy") != "descriptive_only"
    ):
        raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_01"))
    entries = bundle.get("entries")
    if not isinstance(entries, list) or not entries or len(entries) > 500:
        raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_02"))
    codes = set()
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("kind") not in {"clan", "affiliation", "element"}:
            raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_03"))
        code = entry.get("code")
        if not isinstance(code, str) or not code or len(code) > 64 or code in codes:
            raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_04"))
        if entry["kind"] == "element" and code in {"yoton", "futton"}:
            raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_05"))
        codes.add(code)
        if (
            any(issue.get("blocking") for issue in entry.get("issues", []))
            or not isinstance(entry.get("source"), dict)
            or not isinstance(entry.get("features"), list)
        ):
            raise ApplicationValidationError(copy_text("catalogs.lineage_import._validate_bundle.text_06"))


def _entry_plan(entry, decision):
    """Initialize a lineage row for review before resolving its persisted target."""
    return {
        "code": entry["code"],
        "kind": "element" if entry["kind"] == "element" else "clan",
        "name": entry["name"],
        "status": "create",
        "entry_id": None,
        "expected_revision": None,
        "matches": [],
        "reason": "",
        "decision": decision,
    }


async def _plan_imported_entry(connection, entry, origin, result):
    """Keep the original evidence immutable when a catalog definition changes."""
    decision, kind = result["decision"], result["kind"]
    entry_id = origin["element_id"] if kind == "element" else origin["clan_id"]
    target = await read_entry(connection, kind, entry_id)
    result.update(entry_id=entry_id, expected_revision=target["revision"], values=target["values"], origin_exists=True)
    if decision and decision.get("action") == "skip":
        result["status"] = "skip"
    elif (
        decision
        and decision.get("action") == "update"
        and decision.get("entry_id") == entry_id
        and decision.get("expected_revision") == target["revision"]
    ):
        _, result["values"] = await _values(connection, entry, before=target["values"])
        result["status"] = "update"
    elif origin["candidate_sha256"] == fingerprint(entry) and public_definition(
        target["values"]["fields"]
    ) == public_definition(origin["target_snapshot"]["fields"]):
        result["status"] = "unchanged"
    else:
        result.update(status="conflict", reason="Справочник изменился после импорта; исходное свидетельство сохранено.")
    return result


async def _entry_matches(connection, kind, entry):
    """Find existing candidates by name and, for genomes, by stable code."""
    matches = await find_names(connection, kind, entry["name"])
    if kind == "element":
        code_match = await one(connection, db.Element, db.Element.code == entry["code"])
        if code_match and all(row["entry_id"] != code_match["element_id"] for row in matches):
            matches.append({"entry_id": code_match["element_id"], "name": code_match["name"]})
    return matches


async def _plan_target_choice(connection, entry, result):
    """Apply an explicit target choice only to the reviewed catalog revision."""
    decision = result["decision"]
    target = await read_entry(connection, result["kind"], decision.get("entry_id"))
    if decision.get("expected_revision") != target["revision"]:
        result.update(status="conflict", reason="Подтверждение относится к другой версии записи.")
        return result
    result.update(entry_id=target["entry_id"], expected_revision=target["revision"], status=decision["action"])
    _, result["values"] = await _values(connection, entry, before=target["values"])
    if decision["action"] == "reuse" and result["values"] != target["values"]:
        result.update(status="conflict", reason="Источник отличается; выберите явное обновление вместо привязки.")
    return result


async def _plan_unlinked_entry(connection, entry, result):
    """Determine the permitted action for a source without recorded provenance."""
    decision = result["decision"]
    matches = await _entry_matches(connection, result["kind"], entry)
    result["matches"] = matches
    if decision and decision.get("action") == "skip":
        result["status"] = "skip"
        return result
    if matches and not decision:
        result.update(status="conflict", reason="Название уже существует; требуется явное решение.")
        return result
    if decision and decision.get("action") in {"update", "reuse"}:
        return await _plan_target_choice(connection, entry, result)
    if matches:
        result.update(status="conflict", reason="Создание не заменяет существующее определение.")
        return result
    if decision and decision.get("action") not in {"create"}:
        result.update(status="conflict", reason="Новой записи требуется явное создание.")
        return result
    _, result["values"] = await _values(connection, entry)
    return result


async def _plan_entry(connection, entry, source_id, decision):
    """Select the import plan using existing provenance when available."""
    result = _entry_plan(entry, decision)
    origin = None
    if source_id is not None:
        origin = await one(
            connection,
            db.LineageCatalogOrigin,
            db.LineageCatalogOrigin.source_document_id == source_id,
            db.LineageCatalogOrigin.code == entry["code"],
        )
    if origin is not None:
        return await _plan_imported_entry(connection, entry, origin, result)
    return await _plan_unlinked_entry(connection, entry, result)


def _review_choices(bundle, decisions, digest):
    """Validate that every explicit choice belongs to the same source bundle and entry."""
    if decisions is not None and (not isinstance(decisions, dict) or decisions.get("bundle_sha256") != digest):
        raise ConflictError(copy_text("catalogs.lineage_import._review_choices.text_01"))
    choices = (decisions or {}).get("entries", {})
    if not isinstance(choices, dict) or set(choices) - {entry["code"] for entry in bundle["entries"]}:
        raise ApplicationValidationError(copy_text("catalogs.lineage_import._review_choices.text_02"))
    for value in choices.values():
        if not isinstance(value, dict) or value.get("action") not in {
            "create",
            "update",
            "reuse",
            "skip",
            "unchanged",
        }:
            raise ApplicationValidationError(copy_text("catalogs.lineage_import._review_choices.text_03"))
    return choices


def _import_plan(digest, entries):
    """Summarize staged lineage actions and generate the initial decision template."""
    summary = dict(Counter(entry["status"] for entry in entries))
    for status in ("create", "update", "reuse", "skip", "unchanged", "conflict"):
        summary.setdefault(status, 0)
    template = {
        "bundle_sha256": digest,
        "entries": {
            entry["code"]: {"action": entry["status"]}
            for entry in entries
            if entry["status"] in {"create", "unchanged"}
        },
    }
    return {
        "bundle_sha256": digest,
        "entries": entries,
        "summary": summary,
        "decisions_template": template,
        "applied": False,
    }


def _require_reviewed_entries(result, choices):
    """Require explicit decisions for changed rows and reject outstanding conflicts."""
    if result["summary"]["conflict"]:
        raise ConflictError(copy_text("catalogs.lineage_import._require_reviewed_entries.text_01"))
    if any(entry["code"] not in choices for entry in result["entries"] if entry["status"] != "unchanged"):
        raise ApplicationValidationError(copy_text("catalogs.lineage_import._require_reviewed_entries.text_02"))


async def _apply_entry(connection, actor, entry, source_id, source_entry):
    """Write one reviewed definition and retain its original source evidence on first import."""
    saved = await write_entry(
        connection,
        actor,
        entry["kind"],
        entry["values"],
        entry_id=entry["entry_id"],
        expected_revision=entry["expected_revision"],
    )
    target = {"clan_id": saved["entry_id"]} if entry["kind"] == "clan" else {"element_id": saved["entry_id"]}
    if not entry.get("origin_exists"):
        await add(
            connection,
            db.LineageCatalogOrigin,
            source_document_id=source_id,
            code=entry["code"],
            candidate_sha256=fingerprint(source_entry),
            target_snapshot={"fields": public_definition(saved["values"]["fields"])},
            **target,
        )
    entry["entry_id"] = saved["entry_id"]


async def _apply_plan(connection, actor, bundle, result, source_id):
    """Record the bundle and apply each reviewed row that needs a catalog write."""
    if source_id is None:
        source_id = await add(
            connection,
            db.CatalogSourceDocument,
            source_sha256=result["bundle_sha256"],
            payload=deepcopy(bundle),
        )
    source_entries = {entry["code"]: entry for entry in bundle["entries"]}
    for entry in result["entries"]:
        if entry["status"] in {"skip", "unchanged"}:
            continue
        await _apply_entry(connection, actor, entry, source_id, source_entries[entry["code"]])
    result["applied"] = True


async def import_lineages(connection, actor, bundle, decisions=None, *, apply=False):
    """Compare all records before one atomic import of an explicitly reviewed plan."""
    _validate_bundle(bundle)
    digest = fingerprint(bundle)
    choices = _review_choices(bundle, decisions, digest)
    if apply and decisions is None:
        raise ApplicationValidationError(copy_text("catalogs.lineage_import.import_lineages.text_01"))
    if apply:
        await lock_catalog_writes(connection)
    source = await one(connection, db.CatalogSourceDocument, db.CatalogSourceDocument.source_sha256 == digest)
    source_id = source["source_document_id"] if source else None
    entries = [
        await _plan_entry(connection, entry, source_id, choices.get(entry["code"])) for entry in bundle["entries"]
    ]
    result = _import_plan(digest, entries)
    if apply:
        _require_reviewed_entries(result, choices)
        await _apply_plan(connection, actor, bundle, result, source_id)
    return result
