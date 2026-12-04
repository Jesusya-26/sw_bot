"""Plan and atomically apply reviewed catalogs without replacing existing definitions."""

from collections import Counter

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection

from sw_bot.database import models as db
from sw_bot.modules.catalogs.import_contract import bundle_digest, digest, is_blocked, name_key, validate_decisions
from sw_bot.modules.catalogs.import_storage import insert_target, read_state, store_origin


def _plan_entry(entry: dict, state: dict, sources: dict) -> dict:
    """Compare one equipment source entry with its existing definition and origin."""
    row = {
        "code": entry["code"],
        "kind": entry["kind"],
        "name": entry["name"],
        "matches": [],
        "reason": "",
        "issues": entry["issues"],
        "unknown_fields": entry["unknown_fields"],
        "proposed": {
            key: entry[key]
            for key in (
                "fields",
                "attributes",
                "aliases",
                "references",
                "container_profile",
                "puppet_component_profile",
            )
        },
    }
    if is_blocked(entry):
        return dict(row, status="excluded", reason="Unsupported kind, blocking issue or unconfirmed weight.")
    targets = state["targets"][entry["kind"]]
    origin = state["origins"].get(entry["code"])
    if origin:
        target = targets.get(origin["item_template_id"] or origin["social_technique_id"])
        unchanged = origin["candidate_sha256"] == digest(entry) and target is not None
        unchanged = unchanged and target["snapshot"] == origin["target_snapshot"]
        unchanged = unchanged and origin["source_sha256"] == digest(sources[entry["source"]["article_path"]])
        return dict(
            row,
            status="unchanged" if unchanged else "conflict",
            reason="Already imported." if unchanged else "Imported evidence or live definition changed.",
        )
    names = {name_key(name) for name in (entry["name"], *entry["aliases"])}
    matches = [
        target
        for target in targets.values()
        if names & {name_key(name) for name in (target["name"], *target["aliases"])}
    ]
    codes = [target for target in targets.values() if target["code"] == entry["code"]]
    row["matches"] = [
        {"target_id": t["id"], "name": t["name"], "definition": t["snapshot"], "target_sha256": digest(t["snapshot"])}
        for t in (codes or matches)
    ]
    return dict(row, status="code_conflict" if codes else "name_match" if matches else "new")


def _make_plan(bundle: dict, state: dict) -> dict:
    """Collect per-entry decisions into one dry-run import plan."""
    sources = {source["article_path"]: source for source in bundle["sources"]}
    entries = [_plan_entry(entry, state, sources) for entry in bundle["entries"]]
    choices = {
        row["code"]: {"action": "create" if row["status"] in {"new", "unchanged"} else "skip"} for row in entries
    }
    checksum = bundle_digest(bundle)
    return {
        "bundle_sha256": checksum,
        "entries": entries,
        "summary": dict(Counter(row["status"] for row in entries)),
        "applied": False,
        "decisions_template": {"schema_version": 1, "bundle_sha256": checksum, "reviewed": False, "entries": choices},
    }


# pylint: disable-next=too-many-locals
def _selected_entries(bundle: dict, plan: dict, state: dict, decisions: dict) -> tuple[list[dict], dict]:
    """Validate reviewed decisions against the exact source entries in the plan."""
    selected, bindings = [], {}
    by_code = {row["code"]: row for row in plan["entries"]}
    selected_names = {}
    for entry in bundle["entries"]:
        choice, row = decisions["entries"][entry["code"]], by_code[entry["code"]]
        if choice["action"] == "skip":
            continue
        for name in (entry["name"], *entry["aliases"]):
            key = (entry["kind"], name_key(name))
            previous = selected_names.get(key)
            if previous and previous != entry["code"] and not choice.get("allow_name_collision"):
                raise ValueError(f"Resolve the name collision inside the bundle: {entry['name']}.")
            selected_names[key] = entry["code"]
        if row["status"] == "conflict":
            raise ValueError(f"Catalog conflict: {entry['name']}.")
        origin = state["origins"].get(entry["code"])
        if origin:
            target_id = origin["item_template_id"] or origin["social_technique_id"]
            if choice["action"] == "reuse" and choice["target_id"] != target_id:
                raise ValueError("Existing import bindings cannot be remapped.")
            bindings[entry["code"]] = target_id
            continue
        if choice["action"] == "reuse":
            if choice["target_id"] not in state["targets"][entry["kind"]]:
                raise ValueError(f"Reuse target does not exist: {entry['name']}.")
            target = state["targets"][entry["kind"]][choice["target_id"]]
            if digest(target["snapshot"]) != choice["target_sha256"]:
                raise ValueError(f"Reviewed reuse target conflict: {entry['name']}.")
            bindings[entry["code"]] = choice["target_id"]
        elif row["status"] == "code_conflict" or (row["matches"] and not choice.get("allow_name_collision")):
            raise ValueError(f"Resolve the catalog name/code conflict explicitly: {entry['name']}.")
        selected.append(entry)
    return selected, bindings


def _dependency_order(entries: list[dict], bundle: dict, bindings: dict) -> list[tuple[dict, str | None]]:
    """Place base equipment definitions before variants that refer to them."""
    profiles = {e["code"]: e for e in bundle["entries"] if e["puppet_component_profile"]}
    names = {}
    for code, entry in profiles.items():
        for name in (entry["name"], *entry["aliases"]):
            names.setdefault(name_key(name), set()).add(code)
    dependencies = {}
    for entry in entries:
        reference = entry["references"].get("requires_component_name")
        matches = names.get(name_key(reference), set()) if reference else set()
        if reference and (len(matches) != 1 or next(iter(matches)) not in bindings):
            raise ValueError(f"Unresolved component dependency: {entry['name']}.")
        dependencies[entry["code"]] = next(iter(matches)) if matches else None
    remaining, ordered = {e["code"]: e for e in entries if e["puppet_component_profile"]}, []
    while remaining:
        ready = [code for code in remaining if dependencies[code] not in remaining]
        if not ready:
            raise ValueError("Cyclic component dependency.")
        for code in ready:
            ordered.append((remaining.pop(code), dependencies[code]))
    return ordered


# pylint: disable-next=too-many-locals,too-many-branches
async def import_catalog(
    connection: AsyncConnection, bundle: dict, decisions: dict | None = None, *, apply: bool = False
) -> dict:
    """Use the caller's transaction; recheck live data under locks before any writes.

    Lock the catalogs against ordinary application writes as well as concurrent
    imports. The caller commits only after every template, profile and origin is
    saved, and rolls back on any failure. Preview acquires no write locks.
    """
    if apply:
        validate_decisions(bundle, decisions or {})
        await connection.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
        await connection.execute(
            sa.text(
                "LOCK TABLE inventory.item_templates, shinobi.social_techniques, inventory.container_profiles, "
                "inventory.puppet_component_profiles, workflow.catalog_source_documents, "
                "workflow.catalog_entry_origins "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
        )
    state = await read_state(connection)
    plan = _make_plan(bundle, state)
    if decisions is not None and not apply:
        validate_decisions(bundle, decisions)
    if decisions is not None:
        for row in plan["entries"]:
            row["decision"] = decisions["entries"].get(row["code"], {})
    if not apply:
        if decisions is not None:
            _selected_entries(bundle, plan, state, decisions)
        return plan
    selected, bindings = _selected_entries(bundle, plan, state, decisions)
    # Reserve all selected identities before resolving cross-record dependencies.
    available = dict(bindings, **{entry["code"]: None for entry in selected})
    to_create = [entry for entry in selected if decisions["entries"][entry["code"]]["action"] == "create"]
    profile_order = _dependency_order(to_create, bundle, available)
    kinds = {entry["code"]: entry["kind"] for entry in bundle["entries"]}
    for _, dependency in profile_order:
        if dependency and bindings.get(dependency) is not None:
            target = state["targets"][kinds[dependency]][bindings[dependency]]
            if target["snapshot"]["puppet_component_profile"] is None:
                raise ValueError("Reused component dependency has no installation profile.")
    for entry in selected:
        if entry["code"] not in bindings:
            bindings[entry["code"]] = await insert_target(connection, entry)
    for entry in selected:
        if decisions["entries"][entry["code"]]["action"] == "create" and entry["container_profile"]:
            await connection.execute(
                sa.insert(db.ContainerProfile).values(
                    item_template_id=bindings[entry["code"]], **entry["container_profile"]
                )
            )
    for entry, dependency in profile_order:
        if decisions["entries"][entry["code"]]["action"] == "create":
            values = dict(entry["puppet_component_profile"])
            if dependency:
                values["requires_component_template_id"] = bindings[dependency]
            await connection.execute(
                sa.insert(db.PuppetComponentProfile).values(item_template_id=bindings[entry["code"]], **values)
            )
    current = await read_state(connection)
    sources = {source["article_path"]: source for source in bundle["sources"]}
    for entry in selected:
        target_id = bindings[entry["code"]]
        await store_origin(
            connection,
            entry,
            sources[entry["source"]["article_path"]],
            target_id,
            current["targets"][entry["kind"]][target_id]["snapshot"],
            decisions["entries"][entry["code"]],
        )
    await connection.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
    plan["applied"] = True
    plan["created"] = sum(decisions["entries"][e["code"]]["action"] == "create" for e in selected)
    plan["reused"] = len(selected) - plan["created"]
    return plan
