"""Keep confirmations only while the same concrete source reference remains unchanged."""

import json
from collections import defaultdict
from copy import deepcopy

from sw_bot.modules.dossiers.contracts import DossierSnapshot

from .references import import_references


def retain_resolutions(before: dict, after: dict, resolutions: dict) -> dict:
    """Preserve unrelated edits without allowing array shifts to reuse another item's choice."""
    if "profile" not in before or "profile" not in after:
        return {}
    before = DossierSnapshot.from_dict(before).to_dict()
    after = DossierSnapshot.from_dict(after).to_dict()
    old = {path: (kind, name, metadata) for path, kind, name, metadata in import_references(before)}
    new = {path: (kind, name, metadata) for path, kind, name, metadata in import_references(after)}
    retained = {
        path: deepcopy(resolution)
        for path, resolution in resolutions.items()
        if path in old and old[path] == new.get(path) and _same_item(before, after, path)
    }
    for paths in _proposed_technique_groups(old, resolutions):
        if not paths.issubset(retained):
            for path in paths:
                retained.pop(path, None)
    return retained


def _proposed_technique_groups(references, resolutions):
    """Keep all contributing sources of one proposed definition valid together."""
    groups = defaultdict(set)
    for path, (kind, name, metadata) in references.items():
        resolution = resolutions.get(path, {})
        if kind == "combat" and resolution.get("create_new") is True:
            # Match apply_import's effective definition key, including legacy
            # choices whose metadata does not override all source facts.
            key = json.dumps(
                (kind, name, {**metadata, **resolution.get("metadata", {})}), sort_keys=True, ensure_ascii=False
            )
            groups[key].add(path)
    return groups.values()


def _same_item(before, after, path):
    """Confirm that a reference still points to the same item and modification after editing."""
    parts = path.split(".")
    if parts[0] != "inventory":
        return True
    index = int(parts[1])
    if before["inventory"][index]["key"] != after["inventory"][index]["key"]:
        return False
    if len(parts) > 3 and parts[2] == "modifications":
        position = int(parts[3])
        old = before["inventory"][index]["modifications"][position]
        new = after["inventory"][index]["modifications"][position]
        return all(old[field] == new[field] for field in ("name", "modification_type", "author"))
    return True
