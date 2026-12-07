"""Resolve names without silently creating global game catalog entries."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.application.character_access import visible_character
from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.application.identity import Actor
from sw_bot.application.operations import OperationFactory
from sw_bot.database.models import Character, CombatTechnique, Element, ItemTemplate, TelegramUser
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.admin_storage import lock_catalog_writes
from sw_bot.modules.catalogs.authors import is_self_author
from sw_bot.modules.catalogs.canonical import apply_catalog_entry
from sw_bot.modules.catalogs.class_rules import class_reference_codes
from sw_bot.modules.catalogs.deletion import catalog_entry_available
from sw_bot.modules.catalogs.element_controls import (
    control_reference_name,
    eligible_control_stats,
    sync_element_control,
)
from sw_bot.modules.catalogs.equipment_stats import (
    validate_equipped_stat_modifiers,
    validate_equipped_stat_references,
)
from sw_bot.modules.catalogs.grouping import canonical_reference_metadata
from sw_bot.modules.catalogs.item_access import visibility as item_visibility
from sw_bot.modules.catalogs.item_access import visible_entries as visible_items
from sw_bot.modules.catalogs.item_names import item_name_candidates, named_candidates
from sw_bot.modules.catalogs.item_proposals import normalize_proposal
from sw_bot.modules.catalogs.lookup import CATALOGS, lookup
from sw_bot.modules.catalogs.name_search import rank_names
from sw_bot.modules.catalogs.player_browser import catalog_entry, list_catalog
from sw_bot.modules.catalogs.references import import_references
from sw_bot.modules.catalogs.review_retention import retain_resolutions
from sw_bot.modules.catalogs.technique_access import character_visibility
from sw_bot.modules.catalogs.technique_access import visibility as technique_visibility
from sw_bot.modules.catalogs.technique_access import visible_entries as _visible_techniques
from sw_bot.modules.catalogs.technique_order import rank_order_clause
from sw_bot.modules.catalogs.technique_proposals import TECHNIQUE_KINDS, normalize_technique_proposal
from sw_bot.modules.catalogs.technique_taxonomy import validate_classification
from sw_bot.modules.catalogs.technique_views import resolve_technique_views
from sw_bot.modules.characters.hidden_mechanics import public_definition
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.inventory_preflight import validate_inventory_preflight
from sw_bot.modules.economy.effects import positive_id
from sw_bot.modules.inventory.equipment import GROUP_LABELS
from sw_bot.modules.workflow.access import WorkflowRow, load_character_context, load_request_context
from sw_bot.modules.workflow.contracts import DraftDTO
from sw_bot.modules.workflow.queries import load_review_draft
from sw_bot.modules.workflow.storage import add, one

if TYPE_CHECKING:
    from sw_bot.modules.workflow.service import WorkflowService


def validate_resolutions(resolutions: WorkflowRow) -> WorkflowRow:
    """Validate explicit reference matches or proposed catalog records."""
    if not isinstance(resolutions, dict) or len(resolutions) > 10000:
        raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_01"))
    result = {}
    for path, resolution in resolutions.items():
        if not isinstance(path, str) or len(path) > 256 or not isinstance(resolution, dict):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_02"))
        if set(resolution) - {"existing_id", "create_new", "metadata", "self", "unlinked"}:
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_03"))
        if any(
            key in resolution and not isinstance(resolution[key], bool) for key in ("create_new", "self", "unlinked")
        ):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_04"))
        if (
            sum(
                (
                    resolution.get("existing_id") is not None,
                    resolution.get("create_new") is True,
                    resolution.get("self") is True,
                    resolution.get("unlinked") is True,
                )
            )
            != 1
        ):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_05"))
        if resolution.get("existing_id") is not None:
            positive_id(resolution["existing_id"])
        if "metadata" in resolution and not isinstance(resolution["metadata"], dict):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_06"))
        result[path] = deepcopy(resolution)
    return result


# pylint: disable-next=too-many-arguments,too-many-branches,too-many-locals,too-many-return-statements,too-many-statements
async def resolve(
    connection: AsyncConnection,
    kind: str,
    reference: str | None,
    path: str,
    resolutions: WorkflowRow,
    *,
    create: bool = False,
    metadata: WorkflowRow | None = None,
    actor: Actor | None = None,
    subject_user_id: int | None = None,
    dossier_character_id: int | None = None,
    created_techniques: set[tuple[str, int]] | None = None,
) -> int | None:
    """Resolve an explicit catalog choice and create only confirmed new records."""
    if reference is None:
        return None
    if kind == "village" and reference.casefold() in {"none", "нет", "без деревни", "отсутствует"}:
        return None
    resolution = resolutions.get(path)
    if resolution:
        validate_resolutions({path: resolution})
    if resolution and (resolution.get("self") is True or resolution.get("unlinked") is True):
        if kind != "author":
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_01", path=path))
        if resolution.get("unlinked") is True:
            if (metadata or {}).get("requires_self") or (metadata or {}).get("requires_character"):
                raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_02", path=path))
            return None
        if not (metadata or {}).get("self_name"):
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_03", path=path))
    if kind == "author" and is_self_author(reference, (metadata or {}).get("self_name"), resolution):
        return None
    if kind == "author" and (metadata or {}).get("requires_self"):
        raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_04", path=path))
    model, key = CATALOGS[kind]
    if resolution and resolution.get("existing_id"):
        column = getattr(model, key)
        row = await one(
            connection, model, sa.and_(column == resolution["existing_id"], catalog_entry_available(kind, column))
        )
        if row is None:
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_05", path=path))
        if kind != "author" and row.get("is_active") is False:
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_06", path=path))
        if kind == "item" and not await _allowed_items(connection, actor, [row], subject_user_id):
            raise ApplicationValidationError(copy_text("item_proposal.private_denied"))
        if (
            kind in TECHNIQUE_KINDS
            and actor is not None
            and not await _visible_techniques(connection, actor, [row], kind=kind)
        ):
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.get_entry.text_03"))
        return row[key]
    technique_proposal = kind in TECHNIQUE_KINDS and resolution and resolution.get("create_new") is True
    if technique_proposal and "name" in resolution.get("metadata", {}):
        return await _resolve_new_technique(
            connection,
            kind,
            reference,
            metadata or {},
            resolution["metadata"],
            actor,
            create=create,
            dossier_character_id=dossier_character_id,
            created_techniques=created_techniques,
            check_duplicate=True,
        )
    if kind == "class" and len(class_reference_codes(reference)) > 1:
        raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_07", path=path))
    matches = await lookup(connection, kind, reference)
    if kind == "item":
        matches = await _allowed_items(connection, actor, matches, subject_user_id)
    elif kind in TECHNIQUE_KINDS and actor is not None:
        matches = await _visible_techniques(connection, actor, matches, kind=kind)
    if len(matches) == 1 and (
        kind in {"combat", "social"} or not (resolution and resolution.get("create_new") is True)
    ):
        if kind in {"combat", "social"}:
            return matches[0][key]
        for field, value in (metadata or {}).items():
            current = matches[0].get(field)
            if current is None or value is None:
                continue
            try:
                equal = Decimal(str(current)) == Decimal(str(value))
            except InvalidOperation:
                equal = str(current).strip() == str(value).strip()
            if not equal:
                raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_08", path=path, field=field))
        return matches[0][key]
    if resolution and resolution.get("create_new") is True:
        if technique_proposal:
            if not metadata and not resolution.get("metadata"):
                raise ApplicationValidationError("Заполни карточку новой техники перед добавлением в справочник.")
            return await _resolve_new_technique(
                connection,
                kind,
                reference,
                metadata or {},
                resolution.get("metadata", {}),
                actor,
                create=create,
                dossier_character_id=dossier_character_id,
                created_techniques=created_techniques,
            )
        if kind == "item":
            # Old partial proposals remain reviewable, but cannot create underspecified definitions.
            try:
                definition = normalize_proposal(resolution.get("metadata", {}), owner_user_id=subject_user_id)
                await validate_equipped_stat_references(connection, definition["fields"].get("equipped_stat_modifiers"))
            except ApplicationValidationError as exc:
                raise ApplicationValidationError(
                    copy_text("item_proposal.catalog_issue", path=path, reason=exc.public_message)
                ) from exc
            if not create:
                return None
            from sw_bot.modules.catalogs.admin_storage import write_entry  # pylint: disable=import-outside-toplevel

            await lock_catalog_writes(connection)
            created = await write_entry(connection, actor, "item", definition)
            return created["entry_id"]
        if kind == "chakra_control":
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_09", path=path))
        if kind == "stat":
            elements = await lookup(connection, "element", control_reference_name(reference).removesuffix("_control"))
            if elements and all(
                not row.get("has_chakra_control", True) or row.get("is_dojutsu") or row.get("code") == "sakon_ukon"
                for row in elements
            ):
                raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_10", path=path))
        if kind == "author":
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_11", path=path))
        values = dict(metadata or {})
        supplied = resolution.get("metadata", {})
        allowed = {column.name for column in model.__table__.columns} - {
            key,
            "created_at",
            "author_character_id",
            "hidden_mechanics",
        }
        if set(supplied) - allowed:
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_12", path=path))
        values.update(supplied)
        values["name"] = reference
        if kind == "class" and values.get("is_active") is False:
            raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_14", path=path))
        if "code" in allowed:
            values.setdefault("code", f"import_{uuid4().hex[:24]}")
        if kind in {"rank", "stat"}:
            if "sort_order" not in values:
                values["sort_order"] = (
                    (
                        (
                            await connection.execute(sa.select(sa.func.coalesce(sa.func.max(model.sort_order), 0)))
                        ).scalar_one()
                        + 1
                    )
                    if create
                    else 1
                )
        if kind == "item":
            for field in (
                "category",
                "weight",
                "price_ryo",
                "pack_size",
                "is_stackable",
                "is_container",
                "capacity",
                "description",
            ):
                values.setdefault(field, None)
        if kind == "element":
            values = normalize_definition("element", {"fields": values})["fields"]
        _validate_catalog_values(model, values, path)
        if kind == "item":
            try:
                values["equipped_stat_modifiers"] = validate_equipped_stat_modifiers(
                    values.get("equipped_stat_modifiers")
                )
            except ValueError as exc:
                raise ApplicationValidationError(f"{path}: {exc}") from exc
            await validate_equipped_stat_references(connection, values["equipped_stat_modifiers"])
        if not create:
            return None
        if kind == "element":
            await lock_catalog_writes(connection)
        identifier = await add(connection, model, **{k: v for k, v in values.items() if k in allowed})
        if kind == "element":
            await sync_element_control(connection, await one(connection, Element, Element.element_id == identifier))
        return identifier
    raise ApplicationValidationError(copy_text("catalogs.service.resolve.text_15", path=path, reference=reference))


# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _resolve_new_technique(
    connection,
    kind,
    reference,
    source,
    supplied,
    actor,
    *,
    create,
    dossier_character_id,
    created_techniques,
    check_duplicate=False,
):
    """Write exactly the reviewed definition when the dossier itself is materialized."""
    fields = await normalize_technique_proposal(connection, actor, kind, reference, source, supplied)
    owner_dossier = fields.pop("owner_dossier", False)
    if owner_dossier:
        if create and dossier_character_id is None:
            raise ApplicationValidationError(copy_text("technique_proposal.owner_missing"))
        fields["owner_character_id"] = dossier_character_id
    if create:
        await lock_catalog_writes(connection)
    if check_duplicate and (not owner_dossier or dossier_character_id is not None):
        await _require_new_technique_name(connection, kind, actor, fields)
    if not create:
        return None
    identifier = await add(connection, CATALOGS[kind][0], **fields)
    if created_techniques is not None:
        created_techniques.add((kind, identifier))
    return identifier


async def _require_new_technique_name(connection, kind, actor, fields):
    """Do not silently replace or duplicate an existing definition in the same scope."""
    matches = await lookup(connection, kind, fields["name"])
    if actor is not None:
        matches = await _visible_techniques(connection, actor, matches, kind=kind)
    if any(all(row.get(key) == fields.get(key) for key in ("clan_id", "owner_character_id")) for row in matches):
        raise ApplicationValidationError(copy_text("technique_proposal.duplicate"))


# pylint: disable-next=too-many-branches
def _validate_catalog_values(model, values: WorkflowRow, path: str) -> None:
    """Validate confirmed catalog metadata against its persisted column contract."""
    if model is CombatTechnique:
        try:
            validate_classification(values.get("technique_type"), values.get("technique_subtype"))
        except ValueError as exc:
            raise ApplicationValidationError(f"{path}: {exc}") from exc
    # pylint: disable=unidiomatic-typecheck
    for column in model.__table__.columns:
        if column.primary_key or column.name == "created_at":
            continue
        value = values.get(column.name)
        if value is None:
            if not column.nullable and (column.name in values or column.server_default is None):
                raise ApplicationValidationError(
                    copy_text("catalogs.service._validate_catalog_values.text_01", path=path, name=column.name)
                )
            continue
        kind = column.type
        valid = True
        if isinstance(kind, sa.Enum):
            valid = isinstance(value, str) and value in kind.enums
        elif isinstance(kind, sa.Boolean):
            valid = isinstance(value, bool)
        elif isinstance(kind, sa.Integer):
            valid = type(value) is int
        elif isinstance(kind, sa.Numeric):
            try:
                valid = not isinstance(value, bool) and Decimal(str(value)).is_finite()
            except InvalidOperation:
                valid = False
        elif isinstance(kind, sa.String):
            valid = isinstance(value, str) and (kind.length is None or len(value) <= kind.length)
        if not valid:
            raise ApplicationValidationError(
                copy_text("catalogs.service._validate_catalog_values.text_02", path=path, name=column.name)
            )
    if model is ItemTemplate:
        if values.get("equipment_group") is not None and values["equipment_group"] not in GROUP_LABELS:
            raise ApplicationValidationError(copy_text("equipment.invalid_group", name=values.get("name") or path))
        for field in ("weight", "price_ryo", "capacity", "pack_size"):
            value = values.get(field)
            if value is not None and (
                Decimal(str(value)) < 0 or field in {"capacity", "pack_size"} and Decimal(str(value)) == 0
            ):
                raise ApplicationValidationError(
                    copy_text("catalogs.service._validate_catalog_values.text_03", path=path, field=field)
                )
        if values.get("is_container") is False and values.get("capacity") is not None:
            raise ApplicationValidationError(copy_text("catalogs.service._validate_catalog_values.text_04", path=path))


async def _reference_matches(connection, actor, kind, reference, subject_user_id):
    """Combine exact references and visible item alternatives for the review form."""
    matches = await lookup(connection, kind, reference)
    if kind == "author":
        return await _visible_authors(connection, actor, matches)
    if kind in TECHNIQUE_KINDS:
        matches = await _visible_techniques(connection, actor, matches, kind=kind)
        if matches or not isinstance(reference, str):
            return matches
        model, key = CATALOGS[kind]
        scope = await technique_visibility(connection, actor, kind=kind)
        return await named_candidates(
            connection, sa.select(model).where(scope), getattr(model, key), reference, limit=12, ranked=True
        )
    if kind == "item" and isinstance(reference, str):
        alternatives = await item_name_candidates(
            connection,
            reference,
            item_visibility(actor, subject_user_id=subject_user_id),
            catalog_entry_available(kind, ItemTemplate.item_template_id),
            limit=12,
        )
        choices = {row["item_template_id"]: row for row in (*matches, *alternatives)}
        return await _allowed_items(connection, actor, list(choices.values()), subject_user_id)
    return matches


# The projection collects resolved references for inventory preflight in the same transaction.
# pylint: disable-next=too-many-arguments,too-many-positional-arguments
async def _describe_import_reference(
    connection: AsyncConnection,
    actor: Actor,
    resolutions: WorkflowRow,
    reference_data: tuple,
    resolved_references: WorkflowRow | None = None,
    subject_user_id: int | None = None,
) -> WorkflowRow:
    """Project one catalog match without exposing private author character records."""
    path, kind, reference, metadata = reference_data
    matches = await _reference_matches(connection, actor, kind, reference, subject_user_id)
    issue = None
    try:
        resolved_id = await resolve(
            connection,
            kind,
            reference,
            path,
            resolutions,
            metadata=metadata,
            actor=actor,
            subject_user_id=subject_user_id,
        )
        if resolved_references is not None:
            resolved_references[path] = resolved_id
    except ApplicationValidationError as exc:
        issue = exc.public_message
    _, key = CATALOGS[kind]
    return {
        "path": path,
        "kind": kind,
        "reference": reference,
        "metadata": deepcopy(metadata),
        "matches": [{"id": row[key], "name": row["name"]} for row in matches],
        "resolved": issue is None,
        "resolution": deepcopy(resolutions.get(path)),
        "issue": issue,
        "allow_self": kind == "author" and bool(metadata.get("self_name")),
        "allow_unlinked": kind == "author"
        and not (metadata.get("requires_self") or metadata.get("requires_character")),
    }


async def _item_owners(operation, *, entry_id=None, query="", offset=0, limit=20):
    """Resolve unique item owners by character or account name for catalog administrators."""
    if not operation.actor.is_superadmin:
        raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.get_entry.text_03"))
    user = TelegramUser
    character_name = (
        sa.select(Character.name)
        .where(Character.user_id == user.user_id)
        .order_by((Character.status == "active").desc(), Character.character_id.desc())
        .limit(1)
        .scalar_subquery()
    )
    account_name = sa.func.nullif(
        sa.func.trim(sa.func.coalesce(user.first_name, "") + " " + sa.func.coalesce(user.last_name, "")), ""
    )
    name = sa.func.coalesce(character_name, account_name, user.username).label("name")
    stmt = sa.select(user.user_id, name)
    if entry_id is not None:
        stmt = stmt.where(user.user_id == positive_id(entry_id))
    else:
        stmt = stmt.where(name.icontains(query.strip(), autoescape=True))
    rows = await operation.connection.execute(stmt.order_by(name, user.user_id).offset(offset).limit(limit))
    return [{"user_id": row.user_id, "name": row.name or "Имя не указано"} for row in rows]


class CatalogService:
    """Read shared catalogs and record explicit choices in moderator review drafts."""

    def __init__(self, operations: OperationFactory, workflow: WorkflowService) -> None:
        """Bind transaction ownership and the public moderation application facade."""
        self._operations = operations
        self._workflow = workflow

    async def browse_player(self, *, telegram_id, kind, query, offset, category, sort):
        """List definitions under the player's own access rules."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await list_catalog(
                operation.connection, operation.actor.user_id, kind, query, offset, category, sort
            )

    async def get_player_entry(self, *, telegram_id, kind, entry_id):
        """Read one definition under the same visibility rules as the list."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await catalog_entry(operation.connection, operation.actor, kind, entry_id)

    async def get_entry(self, *, telegram_id: int, kind: str, entry_id: int) -> WorkflowRow:
        """Read a catalog record while filtering private character authors."""
        if kind == "item_owner":
            async with self._operations.by_telegram_id(telegram_id) as operation:
                rows = await _item_owners(operation, entry_id=entry_id, limit=1)
                if rows:
                    return rows[0]
                raise ApplicationValidationError(copy_text("catalogs.admin_storage.read_entry.text_01"))
        if kind not in CATALOGS:
            raise ApplicationValidationError(copy_text("catalogs.admin_contract.catalog_model.text_01"))
        model, key = CATALOGS[kind]
        async with self._operations.by_telegram_id(telegram_id) as operation:
            column = getattr(model, key)
            row = await one(
                operation.connection,
                model,
                sa.and_(column == positive_id(entry_id), catalog_entry_available(kind, column)),
            )
            if row is None:
                raise ApplicationValidationError(copy_text("catalogs.admin_storage.read_entry.text_01"))
            if kind in TECHNIQUE_KINDS and not await _visible_techniques(
                operation.connection, operation.actor, [row], kind=kind
            ):
                raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.get_entry.text_03"))
            if kind == "item" and not await visible_items(operation.connection, operation.actor, [row]):
                raise ApplicationValidationError(copy_text("item_proposal.private_denied"))
            if kind == "author":
                if not await _visible_authors(operation.connection, operation.actor, [row]):
                    raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.get_entry.text_03"))
                return {"character_id": row["character_id"], "name": row["name"]}
            if kind == "village":
                return {"village_id": row["village_id"], "name": row["name"]}
            return public_definition(row)

    async def list_references(self, *, telegram_id: int, request_id: int) -> list[WorkflowRow]:
        """Resolve import references against the current review snapshot in one transaction."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            context = await load_request_context(operation.connection, operation.actor, request_id, review=True)
            if context["request_type"] != "character_profile" or context["subject_character_id"] is not None:
                return []
            draft = await load_review_draft(operation.connection, operation.actor, context)
            snapshot = draft["payload"]["snapshot"]
            resolutions = draft["payload"]["resolutions"]
            resolved_references = {}
            rows = [
                await _describe_import_reference(
                    operation.connection,
                    operation.actor,
                    resolutions,
                    reference,
                    resolved_references,
                    context["submitter_user_id"],
                )
                for reference in import_references(snapshot)
            ]
            by_path = {row["path"]: row for row in rows}
            for issue in await validate_inventory_preflight(
                operation.connection, DossierSnapshot.from_dict(snapshot), resolutions, resolved_references
            ):
                path = issue.split(":", 1)[0]
                parts = path.split(".")
                if len(parts) == 2 and parts[0] == "inventory" and parts[1].isdigit() and "справочник" in issue:
                    path += ".name"
                row = by_path.get(path)
                if row is not None:
                    row["resolved"] = False
                    row["issue"] = "\n".join(value for value in (row["issue"], issue) if value)
            return rows

    # Scope and pagination are explicit at this shared catalog boundary.
    # pylint: disable-next=too-many-arguments
    async def search_entries(
        self,
        *,
        telegram_id: int,
        kind: str,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
        subject_character_id: int | None = None,
    ) -> list[WorkflowRow]:
        """Search catalog names while projecting private author records safely."""
        if kind not in CATALOGS and kind != "item_owner":
            raise ApplicationValidationError(copy_text("catalogs.admin_contract.catalog_model.text_01"))
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.search_entries.text_02"))
        page_end = offset + min(max(limit, 1), 50)
        if kind == "item_owner":
            async with self._operations.by_telegram_id(telegram_id) as operation:
                return await _item_owners(operation, query=query, offset=offset, limit=page_end - offset)
        model, key = CATALOGS[kind]
        ordering = [model.name]
        if kind in {"combat", "social"} and hasattr(model, "rank"):
            ordering.insert(0, rank_order_clause(model.rank))
        async with self._operations.by_telegram_id(telegram_id) as operation:
            if kind == "chakra_control":
                return [
                    row
                    for row in await eligible_control_stats(operation.connection)
                    if query.casefold() in row["name"].casefold()
                ][offset:page_end]
            scope = catalog_entry_available(kind, getattr(model, key))
            if kind in TECHNIQUE_KINDS and subject_character_id is not None:
                subject = await load_character_context(operation.connection, operation.actor, subject_character_id)
                scope = character_visibility(subject, kind=kind)
            rows = (
                (
                    await operation.connection.execute(
                        sa.select(model.__table__).where(scope).order_by(*ordering).limit(10000)
                    )
                )
                .mappings()
                .all()
            )
            if kind == "author":
                rows = await _visible_authors(operation.connection, operation.actor, rows)
                return [
                    {"character_id": row["character_id"], "name": row["name"]}
                    for row in rows
                    if query.casefold() in row["name"].casefold()
                ][offset:page_end]
            if kind == "village":
                rows = [{"village_id": row["village_id"], "name": row["name"]} for row in rows]
            if kind in TECHNIQUE_KINDS and subject_character_id is None:
                rows = await _visible_techniques(operation.connection, operation.actor, rows, kind=kind)
            if kind == "item":
                rows = await visible_items(operation.connection, operation.actor, rows)
            rows = [row for row in rows if row.get("is_active", True)]
            if query.strip() and (kind in TECHNIQUE_KINDS or kind == "item"):
                rows = rank_names(rows, query)
            else:
                rows = [row for row in rows if query.casefold() in row["name"].casefold()]
            return [public_definition(row) for row in rows[offset:page_end]]

    async def resolve_reference(self, *, telegram_id: int, kind: str, reference: str | None) -> list[WorkflowRow]:
        """Look up visible reference matches without mutating the shared catalog."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            rows = await lookup(operation.connection, kind, reference)
            if kind == "village":
                rows = [{"village_id": row["village_id"], "name": row["name"]} for row in rows]
            if kind in TECHNIQUE_KINDS:
                rows = await _visible_techniques(operation.connection, operation.actor, rows, kind=kind)
            if kind == "item":
                rows = await visible_items(operation.connection, operation.actor, rows)
            if kind == "author":
                return [
                    {"character_id": row["character_id"], "name": row["name"]}
                    for row in await _visible_authors(operation.connection, operation.actor, rows)
                ]
            return rows

    async def resolve_technique_views(
        self, *, telegram_id: int, techniques: Sequence[Mapping[str, object]]
    ) -> list[WorkflowRow]:
        """Supplement an authorized dossier view without editing its submitted data."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            return await resolve_technique_views(
                operation.connection,
                techniques,
                visibility=await technique_visibility(operation.connection, operation.actor),
                social_visibility=await technique_visibility(operation.connection, operation.actor, kind="social"),
            )

    # pylint: disable-next=too-many-arguments
    async def preview_technique_proposal(
        self, *, telegram_id: int, request_id: int, path: str, expected_version: int, metadata: WorkflowRow
    ) -> WorkflowRow:
        """Preview one definition against the reviewer's current dossier revision."""
        async with self._operations.by_telegram_id(telegram_id) as operation:
            context = await load_request_context(operation.connection, operation.actor, request_id, review=True)
            if context["request_type"] != "character_profile" or context["subject_character_id"] is not None:
                raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_06"))
            draft = await load_review_draft(operation.connection, operation.actor, context)
            if context["status"] != "pending" or draft["revision"] != expected_version:
                raise ConflictError(copy_text("catalogs.service.CatalogService.confirm_entries.text_05"))
            for candidate, kind, name, source in import_references(draft["payload"]["snapshot"]):
                if candidate == path and kind in TECHNIQUE_KINDS:
                    fields = await normalize_technique_proposal(
                        operation.connection, operation.actor, kind, name, source, metadata
                    )
                    if not fields.get("owner_dossier"):
                        await _require_new_technique_name(operation.connection, kind, operation.actor, fields)
                    return fields
        raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_07"))

    # pylint: disable-next=too-many-arguments
    async def propose_entry(
        self,
        *,
        telegram_id: int,
        request_id: int,
        path: str,
        metadata: WorkflowRow | None = None,
        expected_version: int | None = None,
    ) -> DraftDTO:
        """Save a proposed new catalog record in the versioned review draft."""
        card = await self._workflow.preview_decision(telegram_id=telegram_id, request_id=request_id)
        resolutions = dict(card.resolutions)
        resolutions[path] = {"create_new": True, "metadata": metadata or {}}
        return await self._workflow.save_review_draft(
            telegram_id=telegram_id,
            request_id=request_id,
            resolutions=resolutions,
            expected_version=card.version if expected_version is None else expected_version,
        )

    # pylint: disable-next=too-many-arguments
    async def confirm_entry(
        self,
        *,
        telegram_id: int,
        request_id: int,
        path: str,
        existing_id: int | None = None,
        create_new: bool = False,
        metadata: WorkflowRow | None = None,
        expected_version: int | None = None,
        author_self: bool = False,
        author_unlinked: bool = False,
    ) -> DraftDTO:
        """Confirm an existing or proposed record against the current review revision."""
        card = await self._workflow.preview_decision(telegram_id=telegram_id, request_id=request_id)
        return await self.confirm_entries(
            telegram_id=telegram_id,
            request_id=request_id,
            paths=[path],
            existing_id=existing_id,
            create_new=create_new,
            metadata=metadata,
            author_self=author_self,
            author_unlinked=author_unlinked,
            expected_version=card.version if expected_version is None else expected_version,
        )

    # pylint: disable-next=too-many-arguments,too-many-locals,too-many-branches
    async def confirm_entries(
        self,
        *,
        telegram_id: int,
        request_id: int,
        paths: Sequence[str],
        expected_version: int,
        existing_id: int | None = None,
        create_new: bool = False,
        metadata: WorkflowRow | None = None,
        author_self: bool = False,
        author_unlinked: bool = False,
        instance_updates: WorkflowRow | None = None,
    ) -> DraftDTO:
        """Save one explicit choice for identical current references in one draft revision."""
        if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 0:
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_01"))
        if any(not isinstance(mode, bool) for mode in (create_new, author_self, author_unlinked)):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_04"))
        if metadata is not None and not isinstance(metadata, dict):
            raise ApplicationValidationError(copy_text("catalogs.service.validate_resolutions.text_06"))
        if (
            not isinstance(paths, (list, tuple))
            or not paths
            or len(paths) > 10000
            or any(not isinstance(path, str) for path in paths)
            or len(set(paths)) != len(paths)
        ):
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_04"))
        card = await self._workflow.preview_decision(telegram_id=telegram_id, request_id=request_id)
        if card.version != expected_version or card.request.status != "pending":
            raise ConflictError(copy_text("catalogs.service.CatalogService.confirm_entries.text_05"))
        if "profile" not in card.snapshot or card.request.subject_character_id is not None:
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_06"))
        references = {path: (kind, name, source) for path, kind, name, source in import_references(card.snapshot)}
        if any(path not in references for path in paths):
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_07"))
        first = references[paths[0]]
        try:
            canonical_metadata = canonical_reference_metadata(
                [
                    {
                        "path": path,
                        "kind": references[path][0],
                        "reference": references[path][1],
                        "metadata": references[path][2],
                    }
                    for path in paths
                ]
            )
        except ValueError as exc:
            raise ApplicationValidationError(
                copy_text("catalogs.service.CatalogService.confirm_entries.text_08")
            ) from exc
        proposal_metadata = metadata or {}
        if create_new and first[0] in TECHNIQUE_KINDS:
            proposal_metadata = {**canonical_metadata, **proposal_metadata}
            if metadata and "name" in metadata:
                proposal_metadata = await self.preview_technique_proposal(
                    telegram_id=telegram_id,
                    request_id=request_id,
                    path=paths[0],
                    expected_version=expected_version,
                    metadata=metadata,
                )
        resolution = {
            **({"existing_id": existing_id} if existing_id is not None else {}),
            **({"create_new": True, "metadata": proposal_metadata} if create_new else {}),
            **({"self": True} if author_self else {}),
            **({"unlinked": True} if author_unlinked else {}),
        }
        validate_resolutions({paths[0]: resolution})
        _validate_author_resolution(first[0], canonical_metadata, resolution)
        snapshot = deepcopy(card.snapshot)
        if create_new and first[0] in TECHNIQUE_KINDS and "name" in proposal_metadata:
            entry = proposal_metadata
            if first[0] == "combat":
                control_id = entry.get("chakra_control_stat_id")
                control = (
                    await self.get_entry(telegram_id=telegram_id, kind="chakra_control", entry_id=control_id)
                    if control_id
                    else None
                )
                entry = {**entry, "chakra_control_name": control["name"] if control else None}
            for path in paths:
                apply_catalog_entry(snapshot, path, first[0], entry)
        if create_new and first[0] == "item":
            normalize_proposal(proposal_metadata, owner_user_id=card.request.submitter_user_id)
            for path in paths:
                index = int(path.split(".")[1])
                snapshot["inventory"][index]["name"] = proposal_metadata["name"]
                if snapshot.get("schema_version") == 2:
                    snapshot["inventory"][index]["catalog_name"] = proposal_metadata["name"]
        if instance_updates is not None:
            if first[0] != "item" or not create_new or not isinstance(instance_updates, dict):
                raise ApplicationValidationError(copy_text("item_proposal.incomplete"))
            snapshot = _update_item_instances(snapshot, paths, instance_updates)
        if existing_id is not None:
            entry = await self.get_entry(telegram_id=telegram_id, kind=first[0], entry_id=existing_id)
            for path in paths:
                apply_catalog_entry(snapshot, path, first[0], entry)
        resolutions = retain_resolutions(card.snapshot, snapshot, card.resolutions)
        resolutions.update({path: deepcopy(resolution) for path in paths})
        return await self._workflow.save_review_draft(
            telegram_id=telegram_id,
            request_id=request_id,
            resolutions=resolutions,
            snapshot=snapshot,
            expected_version=expected_version,
        )


def _validate_author_resolution(kind, metadata, resolution):
    """Check that the requested authorship mode is allowed for every matched reference."""
    author_self = resolution.get("self")
    author_unlinked = resolution.get("unlinked")
    if author_self or author_unlinked:
        if kind != "author":
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_09"))
        if author_self and not metadata.get("self_name"):
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_10"))
        if author_unlinked and (metadata.get("requires_self") or metadata.get("requires_character")):
            raise ApplicationValidationError(copy_text("catalogs.service.CatalogService.confirm_entries.text_11"))


def _update_item_instances(snapshot, paths, updates):
    """Apply reviewed instance fields only to the items selected for this resolution."""
    indices = {path.split(".")[1] for path in paths}
    if updates.keys() - indices:
        raise ApplicationValidationError(copy_text("item_proposal.incomplete"))
    snapshot = DossierSnapshot.from_dict(snapshot).as_v2().to_dict()
    for index, patch in updates.items():
        if not isinstance(patch, dict) or patch.keys() - {"modifications", "sealed_technique", "description"}:
            raise ApplicationValidationError(copy_text("item_proposal.incomplete"))
        snapshot["inventory"][int(index)].update(deepcopy(patch))
    return DossierSnapshot.from_dict(snapshot).to_dict()


async def _allowed_items(connection, actor, rows, subject_user_id):
    """Require an explicit trusted owner even for internal calls without an actor."""
    if subject_user_id is not None:
        rows = [
            row
            for row in rows
            if row.get("catalog_kind") != "unique"
            or row.get("owner_user_id") == subject_user_id
            or str(subject_user_id) in (row.get("additional_user_ids") or [])
        ]
    if actor is not None:
        return await visible_items(connection, actor, rows, subject_user_id=subject_user_id)
    return [
        row
        for row in rows
        if row.get("catalog_kind") != "unique"
        or row.get("owner_user_id") == subject_user_id
        or str(subject_user_id) in (row.get("additional_user_ids") or [])
    ]


async def _visible_authors(connection, actor: Actor, rows):
    """Filter author identities with the same current privacy policy as dossiers."""
    ids = [row["character_id"] for row in rows]
    allowed = set(
        (
            await connection.execute(
                sa.select(Character.character_id).where(Character.character_id.in_(ids), visible_character(actor))
            )
        ).scalars()
    )
    return [row for row in rows if row["character_id"] in allowed]
