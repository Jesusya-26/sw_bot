"""Superadministrator use cases for shared definitions and reviewed batch changes."""

from copy import deepcopy

import sqlalchemy as sa

from sw_bot.application.errors import ApplicationValidationError, ConflictError
from sw_bot.database import models as db
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_batches import CatalogBatchOperations
from sw_bot.modules.catalogs.admin_contract import field_specs, normalize_definition, normalize_editor_storage
from sw_bot.modules.catalogs.admin_listing import list_entries
from sw_bot.modules.catalogs.admin_storage import (
    changes,
    changes_name,
    deletion_preview,
    find_names,
    lock_catalog_writes,
    read_entry,
    remove_entry,
    validate_inventory,
    validate_references,
    write_entry,
)
from sw_bot.modules.catalogs.element_controls import (
    control_stat_label,
    eligible_control_stats,
    named_control_values,
)
from sw_bot.modules.catalogs.feature_admin import CatalogFeatureOperations
from sw_bot.modules.catalogs.lineage_import import import_lineages

# Use cases keep trusted identity, target, and expected revision explicit.
# pylint: disable=too-many-arguments


class CatalogAdministrationService(CatalogBatchOperations, CatalogFeatureOperations):
    """Keep catalog edits separate from a moderator's dossier reference decisions."""

    async def describe_fields(self, *, telegram_id, kind):
        """Describe editable groups after checking current shared-catalog privileges."""
        async with self._operation(telegram_id) as operation:
            specs = field_specs(kind)
            if kind == "combat":
                choices = [
                    {"value": row["stat_type_id"], "label": row["name"]}
                    for row in await eligible_control_stats(operation.connection)
                ]
                for spec in specs:
                    if spec["path"] == "fields.chakra_control_stat_id":
                        spec["choices"] = choices
            if kind == "item":
                rows = (
                    await operation.connection.execute(sa.select(db.StatType).order_by(db.StatType.sort_order))
                ).mappings()
                choices = [{"value": row["code"], "label": control_stat_label(row) or row["name"]} for row in rows]
                for spec in specs:
                    if spec["path"] == "fields.equipped_stat_modifiers":
                        spec["stat_choices"] = choices
            return specs

    async def import_lineages(self, *, telegram_id, bundle, decisions=None, apply=False):
        """Import reviewed lineage sources with the same trusted actor and audit trail."""
        async with self._operation(telegram_id, lock_user=apply) as operation:
            return await import_lineages(operation.connection, operation.actor, bundle, decisions, apply=apply)

    async def search_entries(self, *, telegram_id, kind, query="", offset=0, limit=10):
        """Return a bounded name search without loading full definitions into a menu."""
        result = await self.list_entries(telegram_id=telegram_id, kind=kind, query=query, offset=offset, limit=limit)
        return {
            "entries": [{"entry_id": row["entry_id"], "name": row["name"]} for row in result["entries"]],
            "has_more": result["has_more"],
        }

    async def list_entries(
        self, *, telegram_id, kind, query="", offset=0, limit=10, sort="default", filters=None, activity="active"
    ):
        """Authenticate before executing a narrow catalog page query."""
        async with self._operation(telegram_id) as operation:
            return await list_entries(
                operation.connection,
                kind,
                query=query,
                offset=offset,
                limit=limit,
                sort=sort,
                filters=filters,
                activity=activity,
            )

    async def get_entry(self, *, telegram_id, kind, entry_id):
        """Read all fields, profiles, usage counts and the confirmation fingerprint."""
        async with self._operation(telegram_id) as operation:
            return await read_entry(operation.connection, kind, entry_id)

    async def deletion_dependencies(self, *, telegram_id, kind, entry_id):
        """Show linked dossier and historical data to a catalog administrator."""
        async with self._operation(telegram_id) as operation:
            return await deletion_preview(operation.connection, kind, entry_id)

    async def delete_entry(self, *, telegram_id, kind, entry_id, expected_revision, impact_revision=None):
        """Authorize and audit removal of a catalog definition."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            await lock_catalog_writes(operation.connection)
            await remove_entry(
                operation.connection,
                operation.actor,
                kind,
                entry_id,
                expected_revision,
                impact_revision=impact_revision,
            )

    async def preview_entry(self, *, telegram_id, kind, values, entry_id=None, expected_revision=None):
        """Validate a patch and show its differences without changing shared records."""
        async with self._operation(telegram_id) as operation:
            before = await read_entry(operation.connection, kind, entry_id) if entry_id is not None else None
            if before and expected_revision != before["revision"]:
                raise ConflictError(
                    copy_text("catalogs.admin_service.CatalogAdministrationService.preview_entry.text_01")
                )
            result = {
                "kind": kind,
                "entry_id": entry_id,
                "before": deepcopy(before["values"]) if before else None,
                "after": deepcopy(values),
                "changes": [],
                "issues": [],
                "usage_count": before["usage_count"] if before else 0,
                "expected_revision": expected_revision,
            }
            try:
                resolved_values = await named_control_values(operation.connection, kind, values)
                if kind == "item":
                    resolved_values = normalize_editor_storage(resolved_values, before["values"] if before else None)
                after = normalize_definition(kind, resolved_values, before=before["values"] if before else None)
                await validate_references(operation.connection, kind, after, entry_id)
                duplicates = []
                if changes_name(before["values"] if before else None, after):
                    duplicates = [
                        row
                        for row in await find_names(
                            operation.connection,
                            kind,
                            after["fields"]["name"],
                            owner_user_id=after["fields"].get("owner_user_id"),
                        )
                        if row["entry_id"] != entry_id
                    ]
                if duplicates:
                    raise ApplicationValidationError(
                        copy_text("catalogs.admin_service.CatalogAdministrationService.preview_entry.text_02")
                    )
                result["after"] = after
                result["changes"] = changes(result["before"], after)
            except ApplicationValidationError as exc:
                result["issues"].append(exc.public_message)
            return result

    async def save_entry(self, *, telegram_id, kind, values, entry_id=None, expected_revision=None):
        """Commit one reviewed definition and its audit evidence in one transaction."""
        async with self._operation(telegram_id, lock_user=True) as operation:
            await lock_catalog_writes(operation.connection)
            before = await read_entry(operation.connection, kind, entry_id, lock=True) if entry_id is not None else None
            if before and expected_revision != before["revision"]:
                raise ConflictError(
                    copy_text("catalogs.admin_service.CatalogAdministrationService.preview_entry.text_01")
                )
            resolved_values = await named_control_values(operation.connection, kind, values)
            if kind == "item":
                resolved_values = normalize_editor_storage(resolved_values, before["values"] if before else None)
            after = normalize_definition(kind, resolved_values, before=before["values"] if before else None)
            result = await write_entry(
                operation.connection,
                operation.actor,
                kind,
                after,
                entry_id=entry_id,
                expected_revision=expected_revision,
            )
            if kind == "item":
                await validate_inventory(operation.connection)
            return result
