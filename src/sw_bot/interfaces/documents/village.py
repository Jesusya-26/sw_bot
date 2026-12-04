"""Readable PDF and lossless JSON views of the same authorized village snapshot."""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES
from sw_bot.interfaces.documents.dossier import render_document
from sw_bot.messages import catalog
from sw_bot.messages import text as copy_text
from sw_bot.modules.missions.contracts import KINDS, RESULTS, STATUSES

SECTIONS = (
    "village",
    "shinobi",
    "buildings",
    "teams",
    "organizations",
    "documents",
    "missions",
    "mission_statistics",
    "budget_transactions",
    "awareness",
)


def _json_value(value):
    """Convert export values to representations supported by JSON."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError("Unsupported village export value")


def _value(value):
    """Format a village record value for the human-readable export."""
    if value is None:
        return copy_text("vexport.unknown")
    if isinstance(value, bool):
        return (
            copy_text("inventory_effects._value.text_02")
            if value
            else copy_text("inventory_effects.compact_effect_blocks.text_02")
        )
    if isinstance(value, (date, datetime)):
        return _date_value(value)
    if isinstance(value, str):
        # A JSON export or app import does not need the rich-text presentation layer.
        from sw_bot.interfaces.telegram.presentation import VALUE_LABELS  # pylint: disable=import-outside-toplevel
        from sw_bot.interfaces.telegram.village_view import BUILDING_TYPES  # pylint: disable=import-outside-toplevel

        return {
            **VALUE_LABELS,
            **KINDS,
            **RESULTS,
            **STATUSES,
            **BUILDING_TYPES,
            "all": copy_text("vexport.all"),
            "village": copy_text("vexport.audience_village"),
            "document": copy_text("vexport.document"),
            "organization": copy_text("village_view.text_03"),
            "note": copy_text("vexport.note"),
            "unknown": copy_text("vexport.unknown"),
        }.get(value, value)
    return str(value)


def _date_value(value):
    """Display aware timestamps in the export timezone and dates without a time."""
    if not isinstance(value, datetime):
        return value.strftime("%d.%m.%Y")
    if value.tzinfo is None:
        return value.strftime("%d.%m.%Y %H:%M")
    local_time = value.astimezone(timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")
    return f"{local_time} {copy_text('vexport.timezone')}"


def _record(row, depth=0):
    """Render one village record without including its stored attachments."""
    lines = []
    priority = (
        "name",
        "title",
        "building_type_name",
        "mission_rank",
        "mission_kind",
        "status",
        "effect",
        "description",
        "body",
    )
    keys = [key for key in priority if key in row] + [key for key in row if key not in priority]
    for key in keys:
        value = row[key]
        label = catalog().get(f"vexport.field.{key}")
        if not label:
            continue
        if isinstance(value, list):
            lines.append("  " * depth + label + ":")
            for member in value:
                lines.extend(_record(member, depth + 1))
                lines.append("")
        elif isinstance(value, dict):
            lines.append("  " * depth + label + ":")
            for name, number in value.items():
                lines.append("  " * (depth + 1) + f"{_value(name)}: {_value(number)}")
        else:
            lines.append("  " * depth + f"{label}: {_value(value)}")
    return lines


class VillageExportRenderer:
    """Use plain headings in documents; Telegram icons do not belong in the PDF font."""

    def render(self, snapshot, export_format):
        """Export the village data in the selected format without files or images."""
        encoded = json.dumps(snapshot, ensure_ascii=False, indent=2, default=_json_value, allow_nan=False).encode(
            "utf-8"
        )
        if len(encoded) > MAX_DOCUMENT_BYTES:
            raise ApplicationValidationError(copy_text("vexport.size_error"))
        if export_format == "json":
            return encoded
        sections = []
        for key in SECTIONS:
            rows = [snapshot[key]] if key == "village" else snapshot.get(key, [])
            body = "\n\n".join("\n".join(_record(row)) for row in rows) or copy_text("vexport.empty")
            sections.append(catalog()[f"vexport.section.{key}"] + "\n\n" + body)
        return render_document(copy_text("vexport.title", name=snapshot["village"]["name"]), sections, "pdf")
