"""Import curated combat techniques without overwriting existing catalog facts."""

from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import sqlalchemy as sa

from sw_bot.database.models import Character, Clan, CombatTechnique, CombatTechniqueImport
from sw_bot.modules.catalogs.admin_contract import normalize_definition
from sw_bot.modules.catalogs.element_controls import required_control_id
from sw_bot.modules.catalogs.import_contract import digest, name_key, read_json


def json_values(value):
    """Make database numerics and supplied integer costs compare identically."""
    if isinstance(value, (Decimal, int, float)) and not isinstance(value, bool):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_values(item) for item in value]
    return value


# pylint: disable-next=too-many-locals,too-many-branches
def validate_bundle(bundle: dict) -> None:
    """Check the version, provenance and reviewed entries of a combat technique import bundle."""
    if bundle.get("schema_version") != 1 or not isinstance(bundle.get("source"), dict):
        raise ValueError("Unsupported combat technique bundle.")
    entries = bundle.get("entries")
    if not isinstance(entries, list) or not entries or len(entries) > 10000:
        raise ValueError("Expected a bounded nonempty technique list.")
    identities, keys, occurrences = set(), set(), set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("fields"), dict):
            raise ValueError("Invalid technique definition.")
        code = entry.get("source_key")
        if not isinstance(code, str) or not code or len(code) > 64 or code in keys:
            raise ValueError("Duplicate or invalid technique source key.")
        keys.add(code)
        supplied = dict(entry["fields"])
        control = supplied.pop("chakra_control_name", None)
        if control is not None and (not isinstance(control, str) or not control.strip()):
            raise ValueError("Invalid control name.")
        fields = normalize_definition("combat", {"fields": supplied})["fields"]
        if fields["rank"] is None or not fields["description"]:
            raise ValueError("Rank and description are required for curated imports.")
        for field in ("activation_chakra_cost", "maintenance_chakra_cost"):
            if json_values(supplied.get(field)) != json_values(fields[field]):
                raise ValueError(f"{code}: effective cost differs from supplied cost; record an explicit override.")
        identity = (name_key(fields["name"]), fields["rank"])
        if identity in identities:
            raise ValueError("Duplicate technique name and rank.")
        identities.add(identity)
        refs = entry.get("references", {})
        if not isinstance(refs, dict) or set(refs) - {"clan_key", "character_key"}:
            raise ValueError("Use only the optional clan and character references.")
        for value in refs.values():
            if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 128):
                raise ValueError("Invalid external reference key.")
        source_ids = entry.get("source_occurrences")
        if not isinstance(source_ids, list) or not source_ids or any(not isinstance(key, str) for key in source_ids):
            raise ValueError("Source occurrences are required.")
        if len(set(source_ids)) != len(source_ids) or occurrences.intersection(source_ids):
            raise ValueError("Each source occurrence must belong to exactly one technique.")
        occurrences.update(source_ids)
        if entry.get("selected_occurrence") not in source_ids:
            raise ValueError("Selected source occurrence is not part of this technique.")
        aliases = entry.get("aliases", [])
        if (
            not isinstance(aliases, list)
            or len(aliases) > 100
            or any(not isinstance(alias, str) or not alias.strip() or len(alias) > 256 for alias in aliases)
        ):
            raise ValueError("Invalid technique aliases.")
    if len(occurrences) != bundle["source"].get("occurrence_count"):
        raise ValueError("Source occurrence coverage is incomplete.")


def load_combat_bundle(path: Path) -> dict:
    """Load combat techniques from the reviewed JSON import document."""
    bundle = read_json(path)
    validate_bundle(bundle)
    source_name = bundle["source"].get("file")
    if not isinstance(source_name, str) or Path(source_name).name != source_name:
        raise ValueError("Source must be a sibling file.")
    source = path.parent / source_name
    if source.resolve().parent != path.resolve().parent or source.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Invalid source path or size.")
    raw = source.read_bytes()
    if sha256(raw).hexdigest() != bundle["source"].get("sha256"):
        raise ValueError("Source checksum does not match the curated bundle.")
    occurrences = read_json(path.parent / "occurrences.json")
    if occurrences.get("source_sha256") != bundle["source"]["sha256"]:
        raise ValueError("Occurrence source checksum differs.")
    source_text = raw.decode("utf-8-sig")
    rows = occurrences.get("occurrences", [])
    known = {row["occurrence_id"] for row in rows}
    used = {key for entry in bundle["entries"] for key in entry["source_occurrences"]}
    if len(known) != len(rows) or known != used:
        raise ValueError("Unknown or missing source occurrence.")
    previous = 0
    for row in rows:
        start, end = row["char_start"], row["char_end"]
        if not isinstance(start, int) or not isinstance(end, int):
            raise ValueError("Source occurrence offsets must be integers.")
        if (
            start < previous
            or end <= start
            or source_text[previous:start].strip()
            or source_text[start:end] != row["raw_text"]
        ):
            raise ValueError("Source occurrence span is invalid.")
        previous = end
    if source_text[previous:].strip():
        raise ValueError("Unaccounted source text remains.")
    return bundle


async def _bound_fields(connection, entry, bindings):
    """Select the catalog fields controlled by this reviewed combat import."""
    supplied = dict(entry["fields"])
    control = supplied.pop("chakra_control_name", None)
    for key, field, model, column in (
        ("clan_key", "clan_id", Clan, Clan.clan_id),
        ("character_key", "owner_character_id", Character, Character.character_id),
    ):
        reference = entry.get("references", {}).get(key)
        if reference is not None:
            identifier = bindings.get(key, {}).get(reference)
            if identifier is None:
                return None
            if isinstance(identifier, bool) or not isinstance(identifier, int) or identifier <= 0:
                raise ValueError("Bindings must contain positive database IDs.")
            if supplied.get(field) not in (None, identifier):
                raise ValueError("External binding contradicts the supplied restriction.")
            supplied[field] = identifier
        identifier = supplied.get(field)
        if identifier is not None:
            exists = (
                await connection.execute(sa.select(column).select_from(model).where(column == identifier))
            ).first()
            if not exists:
                raise ValueError("Bound clan or character does not exist.")
    # The source says KKG, but does not identify a concrete control stat. Keep that rule in the description.
    if control == "ККГ":
        control = None
    if control == "Ин":
        control = "yin_control"
    supplied["chakra_control_stat_id"] = await required_control_id(
        connection, supplied.get("chakra_control_stat_id"), control
    )
    return normalize_definition("combat", {"fields": supplied})["fields"]


# pylint: disable-next=too-many-locals,too-many-branches,too-many-statements
async def import_combat_bundle(connection, bundle: dict, *, apply=False, bindings=None, decisions=None) -> dict:
    """Use the caller's transaction; recheck definitions under a lock before any insert."""
    validate_bundle(bundle)
    updates = {}
    if decisions is not None:
        if (
            not isinstance(decisions, dict)
            or decisions.get("bundle_sha256") != digest(bundle)
            or decisions.get("reviewed") is not True
            or not isinstance(decisions.get("updates"), dict)
        ):
            raise ValueError("Updates require reviewed decisions pinned to the current bundle.")
        updates = decisions["updates"]
        if set(updates) - {entry["source_key"] for entry in bundle["entries"]}:
            raise ValueError("Update decisions contain unknown technique keys.")
        for choice in updates.values():
            if not isinstance(choice, dict) or set(choice) != {"target_id", "target_sha256"}:
                raise ValueError("Invalid pinned update decision.")
            if (
                isinstance(choice["target_id"], bool)
                or not isinstance(choice["target_id"], int)
                or choice["target_id"] <= 0
                or not isinstance(choice["target_sha256"], str)
            ):
                raise ValueError("Invalid pinned update decision.")
    bindings = {} if bindings is None else bindings
    if not isinstance(bindings, dict) or set(bindings) - {"clan_key", "character_key"}:
        raise ValueError("Invalid binding map.")
    if any(not isinstance(value, dict) for value in bindings.values()):
        raise ValueError("Bindings must be maps of external keys to database IDs.")
    if apply:
        await connection.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
        await connection.execute(
            sa.text(
                "LOCK TABLE shinobi.combat_techniques, workflow.combat_technique_imports IN SHARE ROW EXCLUSIVE MODE"
            )
        )
    existing = [dict(row) for row in (await connection.execute(sa.select(CombatTechnique))).mappings()]
    origins = {
        row["source_key"]: dict(row) for row in (await connection.execute(sa.select(CombatTechniqueImport))).mappings()
    }
    by_id = {row["combat_technique_id"]: row for row in existing}
    by_name = {}
    for row in existing:
        by_name.setdefault((name_key(row["name"]), row["rank"]), []).append(row)
    plan = {
        "source_sha256": bundle["source"]["sha256"],
        "bundle_sha256": digest(bundle),
        "applied": False,
        "entries": [],
    }
    pending = []
    for entry in bundle["entries"]:
        code = entry["source_key"]
        row = {"source_key": code, "name": entry["fields"]["name"], "issues": entry.get("issues", [])}
        fields = await _bound_fields(connection, entry, bindings)
        if fields is None:
            published = code in origins or bool(by_name.get((name_key(row["name"]), entry["fields"]["rank"])))
            row["status"] = "conflict" if published else "deferred"
            row["reason"] = (
                "Bind the clan or character before changing an existing technique's access."
                if published
                else "An external clan or character reference has no confirmed binding."
            )
            plan["entries"].append(row)
            continue
        snapshot = json_values(fields)
        origin_snapshot = {
            "fields": snapshot,
            "aliases": entry.get("aliases", []),
            "alias_keys": sorted({name_key(alias) for alias in entry.get("aliases", [])}),
        }
        fingerprint = digest(origin_snapshot)
        origin = origins.get(code)
        matches = by_name.get((name_key(fields["name"]), fields["rank"]), [])
        target = by_id.get(origin["combat_technique_id"]) if origin else matches[0] if len(matches) == 1 else None
        equal = target is not None and json_values({key: target.get(key) for key in fields}) == snapshot
        if origin:
            status = "unchanged" if equal and origin["definition_sha256"] == fingerprint else "conflict"
        elif matches:
            status = "reuse" if equal else "conflict"
        else:
            status = "create"
        choice = updates.get(code)
        if choice is not None and status != "unchanged":
            target = by_id.get(choice["target_id"])
            current = json_values({key: target.get(key) for key in fields}) if target else None
            if (
                target is None
                or digest(current) != choice["target_sha256"]
                or (name_key(target["name"]), target["rank"]) != (name_key(fields["name"]), fields["rank"])
                or origin
                and origin["combat_technique_id"] != choice["target_id"]
            ):
                raise ValueError("Reviewed target changed; compare the database again before updating.")
            status = "update"
        row.update(status=status, combat_technique_id=target["combat_technique_id"] if target else None)
        if status == "conflict":
            row["proposed"] = snapshot
            row["matches"] = [
                {
                    "combat_technique_id": match["combat_technique_id"],
                    "fields": json_values({key: match.get(key) for key in fields}),
                }
                for match in ([target] if origin and target else matches)
            ]
        plan["entries"].append(row)
        pending.append((entry, fields, origin_snapshot, fingerprint, row))
    plan["summary"] = dict(Counter(row["status"] for row in plan["entries"]))
    if apply:
        if plan["summary"].get("conflict"):
            raise ValueError("Combat import conflicts require explicit curation; no definitions were overwritten.")
        for entry, fields, snapshot, fingerprint, row in pending:
            if row["status"] == "unchanged":
                continue
            if row["status"] == "create":
                row["combat_technique_id"] = (
                    await connection.execute(
                        sa.insert(CombatTechnique).values(**fields).returning(CombatTechnique.combat_technique_id)
                    )
                ).scalar_one()
            elif row["status"] == "update":
                await connection.execute(
                    sa.update(CombatTechnique)
                    .where(CombatTechnique.combat_technique_id == row["combat_technique_id"])
                    .values(**fields)
                )
            origin_values = {
                "source_key": entry["source_key"],
                "combat_technique_id": row["combat_technique_id"],
                "source_sha256": bundle["source"]["sha256"],
                "definition_sha256": fingerprint,
                "snapshot": snapshot,
            }
            if entry["source_key"] in origins:
                await connection.execute(
                    sa.update(CombatTechniqueImport)
                    .where(CombatTechniqueImport.source_key == entry["source_key"])
                    .values(**origin_values)
                )
            else:
                await connection.execute(sa.insert(CombatTechniqueImport).values(**origin_values))
        await connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
        plan["applied"] = True
    return plan
