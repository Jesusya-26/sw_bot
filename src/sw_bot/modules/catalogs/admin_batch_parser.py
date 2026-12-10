"""Read explicit catalog records from JSON, CSV and labeled text blocks."""

import csv
import io
import json
import math
import re
from decimal import Decimal

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.messages import text as copy_text
from sw_bot.modules.catalogs.admin_contract import LABELS, field_specs
from sw_bot.modules.catalogs.technique_taxonomy import SUBTYPE_TYPES, normalize_subtype, normalize_type

MAX_SOURCE_BYTES = 2_000_000
MAX_BATCH_ENTRIES = 500


class _ExactNumber(str):
    """Retain a JSON number token until its destination field determines the representation."""


def _json_object(pairs):
    """Decode a JSON object for fields that preserve structured metadata."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._json_object.text_01", key=key))
        result[key] = value
    return result


def _invalid_constant(value):
    """Reject Python's nonstandard JSON numeric constants at the input boundary."""
    raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._invalid_constant.text_01", value=value))


def _read_json(value, *, preserve_numbers=False):
    """Keep SQL numeric input exact and reject text PostgreSQL JSON cannot persist."""
    try:
        parsed = json.loads(
            value,
            parse_float=_ExactNumber if preserve_numbers else float,
            object_pairs_hook=_json_object,
            parse_constant=_invalid_constant,
        )
        json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._read_json.text_01")) from exc
    return parsed


def _native_json(value, depth=0):
    """Restore JSON numeric types while rejecting values a float would silently round."""
    if depth > 128:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._native_json.text_01"))
    if isinstance(value, _ExactNumber):
        number = Decimal(value)
        if number == number.to_integral_value():
            if number.adjusted() >= 4300:
                raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._native_json.text_02"))
            return int(number)
        result = float(number)
        if not math.isfinite(result) or Decimal(str(result)) != number:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._native_json.text_03"))
        return result
    if isinstance(value, dict):
        return {key: _native_json(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_native_json(item, depth + 1) for item in value]
    return value


def _aliases(kind):
    """Map accepted source headers to their canonical field names."""
    result = {name.casefold(): f"fields.{name}" for name in LABELS}
    for spec in field_specs(kind, include_internal=True):
        result[spec["path"].casefold()] = spec["path"]
        if spec["path"].startswith("fields."):
            result[spec["label"].casefold()] = spec["path"]
    result.update(
        {
            "имя": "fields.name",
            "название": "fields.name",
            "вид": "fields.technique_type",
            "тип": "fields.technique_type",
            "чакра на активацию": "fields.activation_chakra_cost",
            "базовая": "fields.is_basic",
            "классификация": "fields.technique_type",
            "контроль чакры": "fields.chakra_control_stat_id",
            "чакра": "fields.activation_chakra_cost",
            "затраты чакры": "fields.activation_chakra_cost",
            "поддержание": "fields.maintenance_chakra_cost",
            "вес": "fields.weight",
            "цена": "fields.price_ryo",
        }
    )
    return result


def _scalar(spec, value):
    """Convert one source cell according to the target catalog field."""
    if isinstance(value, _ExactNumber) and spec["type"] in {"text", "enum"}:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._scalar.text_01", label=spec["label"]))
    if not isinstance(value, str):
        return _native_scalar(spec, value)
    value = value.strip()
    normalized = value.casefold()
    if normalized in {"null", "не указано", "неизвестно", "—", "-"}:
        return None
    if spec["type"] == "boolean":
        return {"да": True, "true": True, "1": True, "нет": False, "false": False, "0": False}.get(normalized, value)
    if spec["type"] == "json":
        return _read_json(value)
    if spec["type"] == "enum":
        return next(
            (
                choice["value"]
                for choice in spec["choices"]
                if normalized in {choice["label"].casefold(), choice["value"].casefold()}
            ),
            value,
        )
    return value.replace(",", ".") if spec["type"] == "decimal" else value


def _native_scalar(spec, value):
    """Validate already parsed values while retaining exact source numbers."""
    if spec["type"] == "json":
        return _native_json(value)
    if value is not None and spec["type"] in {"enum", "text"}:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._scalar.text_02", label=spec["label"]))
    return value


def _values(kind, fields):
    """Extract editable fields from one source row, ignoring row control columns."""
    if not isinstance(fields, dict):
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_01"))
    aliases = _aliases(kind)
    specs = {spec["path"]: spec for spec in field_specs(kind, include_internal=True)}
    result = {}
    for key, value in fields.items():
        if not isinstance(key, str):
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_02"))
        if key in {"fields", "container_profile", "puppet_component_profile"}:
            _merge_group(result, specs, key, value)
            continue
        path = aliases.get(key.strip().casefold())
        if path not in specs:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_08", key=key))
        group, name = path.split(".", 1)
        if group in result and (result[group] is None or name in result[group]):
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_09", key=key))
        parsed = _scalar(specs[path], value)
        if (
            name == "chakra_control_stat_id"
            and key.strip().casefold() in {"контроль чакры", "вид контроля чакры"}
            and parsed is not None
            and (not isinstance(parsed, str) or not any(letter.isalpha() for letter in parsed))
        ):
            raise ApplicationValidationError("Укажите название вида контроля чакры.")
        result.setdefault(group, {})[name] = parsed
    if kind == "combat":
        _normalize_combat_fields(result.setdefault("fields", {}))
    return result


def _merge_group(result, specs, key, value):
    """Merge an explicit field group and reject mixed or duplicate definitions."""
    if value is None:
        if key == "fields":
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_03"))
        if key in result:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_04", key=key))
        result[key] = None
        return
    if not isinstance(value, dict):
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_07", key=key))
    for nested_key, nested_value in value.items():
        path = f"{key}.{nested_key}"
        if path not in specs:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_05", path=path))
        if key in result and (result[key] is None or nested_key in result[key]):
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_06", path=path))
        result.setdefault(key, {})[nested_key] = _scalar(specs[path], nested_value)


def _normalize_combat_fields(fields):
    """Resolve legacy subtype names and preserve an explicit compatible type."""
    value = fields.get("technique_type")
    subtype = normalize_subtype(value)
    if isinstance(subtype, str) and subtype in SUBTYPE_TYPES:
        explicit = fields.get("technique_subtype")
        if explicit is not None and normalize_subtype(explicit, SUBTYPE_TYPES[subtype]) != subtype:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._values.text_10"))
        fields["technique_subtype"] = subtype
        fields["technique_type"] = SUBTYPE_TYPES[subtype]
    elif value is not None:
        fields["technique_type"] = normalize_type(value)
    if fields.get("technique_subtype") is not None:
        fields["technique_subtype"] = normalize_subtype(fields["technique_subtype"], fields.get("technique_type"))
        fields.setdefault("technique_type", SUBTYPE_TYPES.get(fields["technique_subtype"]))


def _read_csv(text):
    """Use the header when uneven rows prevent delimiter detection; retain every cell."""
    try:
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
        except csv.Error:
            dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t")
        reader = csv.DictReader(io.StringIO(text), dialect=dialect)
        if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._read_csv.text_01"))
        return list(reader)
    except csv.Error as exc:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._read_csv.text_02")) from exc


def _csv_patch(kind, record):
    """Omit unfilled cells while keeping explicit unknown tokens and rejecting unnamed extras."""
    aliases = _aliases(kind)
    metadata = {
        "entry_id",
        "expected_revision",
        "revision",
        "kind",
        "values",
        "fields",
        "container_profile",
        "puppet_component_profile",
    }
    for key in record:
        if not isinstance(key, str) or not key.strip():
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._csv_patch.text_01"))
        if key.strip().casefold() not in aliases and key not in metadata:
            raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._csv_patch.text_02", key=key))
    return {
        key: value
        for key, value in record.items()
        if value is not None and (not isinstance(value, str) or value.strip())
    }


def parse_batch(kind, source_text):
    """Preserve every record and report row-level errors instead of dropping fields."""
    if not isinstance(source_text, str) or not source_text.strip():
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_01"))
    try:
        source_size = len(source_text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_02")) from exc
    if source_size > MAX_SOURCE_BYTES:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_01"))
    text = source_text.lstrip("\ufeff").strip()
    csv_source = False
    if text.startswith(("[", "{")):
        raw = _read_json(text, preserve_numbers=True)
        if isinstance(raw, dict):
            raw = raw.get("entries", [raw])
    elif any(separator in text.splitlines()[0] for separator in (",", ";", "\t")):
        raw = _read_csv(text)
        csv_source = True
    else:
        raw = _text_blocks(text)
    if not isinstance(raw, list) or not raw or len(raw) > MAX_BATCH_ENTRIES:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_04"))
    result = []
    for index, record in enumerate(raw):
        row = {"index": index, "kind": kind, "entry_id": None, "expected_revision": None, "values": {}, "issues": []}
        row["source_record"] = record
        try:
            _populate_batch_row(row, kind, record, csv_source=csv_source)
        except ApplicationValidationError as exc:
            row["issues"].append(exc.public_message)
        row["name"] = str(row["values"].get("fields", {}).get("name") or f"Запись {index + 1}")
        result.append(row)
    return result


def _populate_batch_row(row, kind, record, *, csv_source):
    """Extract editing controls and typed fields from one source record."""
    if not isinstance(record, dict):
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_05"))
    record = _csv_patch(kind, record) if csv_source else dict(record)
    if record.pop("kind", kind) != kind:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_06"))
    row["entry_id"] = record.pop("entry_id", None)
    row["entry_id"] = _parse_entry_id(row["entry_id"])
    row["expected_revision"] = record.pop("expected_revision", record.pop("revision", None))
    body = record.pop("values", None)
    if body is not None and record:
        raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser.parse_batch.text_08"))
    row["values"] = _values(kind, record if body is None else body)


def _parse_entry_id(value):
    """Normalize a textual ID while preserving values validated by the staging service."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if not value:
        return None
    if re.fullmatch(r"[1-9]\d{0,18}", value) and int(value) <= 2**63 - 1:
        return int(value)
    raise ApplicationValidationError(copy_text("catalogs.admin_batches.stage_row.text_01"))


def _text_blocks(text):
    """Accept repeated name headers or explicit separators without splitting descriptions."""
    rows = []
    current = {}
    previous = None
    for line in text.splitlines():
        if line.strip() in {"---", "***"}:
            if current:
                rows.append(current)
            current, previous = {}, None
            continue
        match = re.match(r"^\s*([^:]{1,80}):\s*(.*)$", line)
        if match:
            key, value = match.groups()
            if key.strip().casefold() in {"название", "имя", "name"} and any(
                name.casefold() in {"название", "имя", "name"} for name in current
            ):
                rows.append(current)
                current = {}
            if key in current:
                raise ApplicationValidationError(copy_text("catalogs.admin_batch_parser._text_blocks.text_01", key=key))
            current[key] = value
            previous = key
        elif previous is not None:
            current[previous] += "\n" + line
        elif line.strip():
            header = re.fullmatch(r"(.+?)(?:\s*\[([EDCBAS])\])?", line.strip())
            current["name"] = header[1]
            if header[2]:
                current["rank"] = header[2]
            previous = "description"
            current[previous] = ""
    if current:
        rows.append(current)
    return rows
