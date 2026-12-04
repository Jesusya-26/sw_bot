"""Validated, transport-independent contract for a reviewed village import."""

import copy
import hashlib
import json
import re
from urllib.parse import urlsplit

MAX_SOURCE_BYTES = 10 * 1024 * 1024
MAX_ENTRIES = 4096
BUILDING_TYPES = frozenset(
    {"defensive", "operational", "farm", "mine", "entertainment", "other", "industrial", "special", "complex"}
)


class BundleValidationError(ValueError):
    """A source or bundle cannot be imported without correction."""


def _fail(message):
    """Report an invalid import bundle through the dedicated validation error."""
    raise BundleValidationError(message)


def _object(value, fields, context):
    """Require an object with exactly the fields in the versioned bundle contract."""
    if not isinstance(value, dict) or set(value) != set(fields.split()):
        _fail(f"{context}: expected exactly {fields}")


def _text(value, context, *, nullable=False, maximum=MAX_SOURCE_BYTES):
    """Validate source text length and explicit nullability for a bundle field."""
    if value is None and nullable:
        return
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        _fail(f"{context}: expected nonempty text")
    try:
        value.encode("utf8")
    except UnicodeEncodeError as exc:
        raise BundleValidationError(f"{context}: invalid UTF-8 text") from exc


def _integer(value, context, maximum=2**31 - 1):
    """Require a nonnegative integer within the given bundle limit."""
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
        _fail(f"{context}: expected integer between 0 and {maximum}")


def _key(value, context):
    """Validate a stable machine key used to match imported records across runs."""
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.:-]{0,127}", value):
        _fail(f"{context}: invalid import key")


def _url(value, context):
    """Validate an optional source URL before accepting it into the bundle."""
    if value is None:
        return
    _text(value, context, maximum=1024)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            _fail(f"{context}: expected HTTP(S) URL without credentials")
        if any(char.isspace() or ord(char) < 32 for char in value):
            _fail(f"{context}: invalid URL")
    except ValueError as exc:
        raise BundleValidationError(f"{context}: invalid URL") from exc


def _rows(value, context):
    """Require a bounded array of objects with the given fields."""
    if not isinstance(value, list) or len(value) > MAX_ENTRIES:
        _fail(f"{context}: expected bounded list")
    return value


def _unique(rows, field, context):
    """Reject repeated identifiers in a bundle section."""
    values = [row[field] for row in rows]
    if len(values) != len(set(values)):
        _fail(f"{context}: duplicate {field}")


def _json_pairs(pairs):
    """Reject duplicate JSON object keys during decoding."""
    result = {}
    for key, value in pairs:
        if key in result:
            _fail(f"JSON: duplicate key {key}")
        result[key] = value
    return result


def read_source_json(raw):
    """Decode an export without changing a single source byte."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_SOURCE_BYTES:
        _fail("Source JSON must be nonempty and at most 10 MiB")
    try:
        source = raw.decode("utf8")
        parsed = json.loads(
            source, object_pairs_hook=_json_pairs, parse_constant=lambda value: _fail(f"JSON: invalid constant {value}")
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise BundleValidationError("Source must be valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("messages"), list):
        _fail("Source must contain a Telegram messages list")
    if len(parsed["messages"]) > MAX_ENTRIES:
        _fail("Too many source messages")
    return source, parsed


def validate_bundle(bundle: dict) -> dict:
    """Validate every imported field and return an independent plain dictionary."""
    _object(
        bundle,
        "schema_version source_json source_sha256 source_file_name profile awareness "
        "mission_statistics buildings teams documents warnings",
        "bundle",
    )
    version = bundle["schema_version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        _fail("Unsupported bundle schema_version")
    _validate_source(bundle)
    _validate_profile(bundle["profile"])
    _validate_awareness(_rows(bundle["awareness"], "awareness"))
    _validate_statistics(_rows(bundle["mission_statistics"], "mission_statistics"))
    _validate_buildings(_rows(bundle["buildings"], "buildings"))
    _validate_teams(_rows(bundle["teams"], "teams"))
    _validate_documents(_rows(bundle["documents"], "documents"))
    for warning in _rows(bundle["warnings"], "warnings"):
        _text(warning, "warning")
    return copy.deepcopy(bundle)


def _validate_source(bundle):
    """Verify the source payload, digest and archive filename."""
    _text(bundle["source_json"], "source_json")
    raw = bundle["source_json"].encode("utf8")
    read_source_json(raw)
    expected_hash = hashlib.sha256(raw).hexdigest()
    if bundle["source_sha256"] != expected_hash:
        _fail("source_sha256 does not match unchanged source_json")
    filename = bundle["source_file_name"]
    _text(filename, "source_file_name", maximum=255)
    if any(c in filename for c in "/\\:") or filename in {".", ".."} or any(ord(c) < 32 for c in filename):
        _fail("source_file_name must be a safe basename")


def _validate_profile(profile):
    """Validate fields required for the reviewed village profile."""
    _object(profile, "code leader_name base_farms base_mines budget_ryo", "profile")
    if profile["code"] != "konoha":
        _fail("Only the reviewed konoha profile is supported")
    _text(profile["leader_name"], "leader_name", maximum=255)
    for field in ("base_farms", "base_mines", "budget_ryo"):
        _integer(profile[field], field, maximum=2**63 - 1 if field == "budget_ryo" else 2**31 - 1)


def _validate_awareness(awareness):
    """Validate scores for supported villages and reject repeated targets."""
    for row in awareness:
        _object(row, "target_code value", "awareness")
        if row["target_code"] not in ("iwa", "shiga"):
            _fail("Unsupported awareness target")
        _integer(row["value"], "awareness value", maximum=10)
    _unique(awareness, "target_code", "awareness")


def _validate_statistics(statistics):
    """Validate mission totals for each rank."""
    for row in statistics:
        _object(row, "rank success_count failure_count", "mission_statistics")
        if row["rank"] not in ("D", "C", "B", "A", "S"):
            _fail("Invalid mission rank")
        _integer(row["success_count"], "success_count")
        _integer(row["failure_count"], "failure_count")
    _unique(statistics, "rank", "mission_statistics")


def _validate_buildings(buildings):
    """Validate building records and their parent relationships."""
    for row in buildings:
        _object(row, "import_key name building_type_code description source_url parent_key is_complex", "building")
        _key(row["import_key"], "building import_key")
        _text(row["name"], "building name", maximum=255)
        _text(row["description"], "building description")
        _url(row["source_url"], "building source_url")
        if not isinstance(row["building_type_code"], str) or row["building_type_code"] not in BUILDING_TYPES:
            _fail("Invalid building type")
        if not isinstance(row["is_complex"], bool):
            _fail("Invalid building type or complex flag")
        if row["is_complex"] != (row["building_type_code"] == "complex"):
            _fail("Complex flag and type disagree")
        if row["parent_key"] is not None:
            _key(row["parent_key"], "parent_key")
    _unique(buildings, "import_key", "buildings")
    _unique(buildings, "name", "buildings")
    parents = {row["import_key"]: row["parent_key"] for row in buildings}
    _validate_building_parents(parents)


def _validate_building_parents(parents):
    """Reject references to missing parents and cycles in the building hierarchy."""
    for key in parents:
        seen = set()
        current = key
        while current is not None:
            if current not in parents or current in seen:
                _fail("Building parent is missing or cyclic")
            seen.add(current)
            current = parents[current]


def _validate_teams(teams):
    """Validate team records, member names and unique assignments within each team."""
    for row in teams:
        _object(row, "import_key name description source_url members", "team")
        _key(row["import_key"], "team import_key")
        _text(row["name"], "team name", maximum=255)
        _text(row["description"], "team description")
        _url(row["source_url"], "team source_url")
        members = _rows(row["members"], "members")
        for name in members:
            _text(name, "member name", maximum=255)
        if len(set(members)) != len(members):
            _fail("Duplicate team member name")
    _unique(teams, "import_key", "teams")
    _unique(teams, "name", "teams")


def _validate_documents(documents):
    """Validate document kinds, privacy and the presence of content."""
    for row in documents:
        _object(row, "import_key title kind body source_url is_private", "document")
        _key(row["import_key"], "document import_key")
        _text(row["title"], "document title", maximum=255)
        _text(row["body"], "document body", nullable=True)
        _url(row["source_url"], "document source_url")
        if row["kind"] not in ("document", "organization", "note") or not isinstance(row["is_private"], bool):
            _fail("Invalid document kind or private flag")
        if row["body"] is None and row["source_url"] is None:
            _fail("A document needs a body or source URL")
    _unique(documents, "import_key", "documents")


def bundle_digest(bundle: dict, member_bindings=None) -> str:
    """Hash reviewed content and explicit character bindings in canonical order."""
    content = validate_bundle(bundle)
    bindings = {} if member_bindings is None else member_bindings
    if not isinstance(bindings, dict):
        _fail("member_bindings must map source names to existing character IDs")
    names = {name for team in content["teams"] for name in team["members"]}
    for name, character_id in bindings.items():
        if name not in names:
            _fail("Member binding name is not present in the source teams")
        _integer(character_id, "character_id", maximum=2**63 - 1)
        if character_id == 0:
            _fail("character_id must be positive")
    if len(set(bindings.values())) != len(bindings):
        _fail("Multiple source names cannot bind to one character")
    del content["source_json"]
    del content["source_file_name"]
    for field in ("awareness", "mission_statistics", "buildings", "teams", "documents"):
        content[field] = sorted(content[field], key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))
    content["warnings"] = sorted(content["warnings"])
    content["member_bindings"] = bindings
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf8")).hexdigest()
