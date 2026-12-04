"""Project authoritative linked names without overwriting submitted source documents."""

import re
from copy import deepcopy
from decimal import Decimal


def apply_catalog_entry(snapshot, path, kind, entry):
    """Replace a reviewed reference with its catalog spelling and technique facts."""
    parts = path.split(".")
    parent = snapshot
    for part in parts[:-1]:
        parent = parent[int(part)] if isinstance(parent, list) else parent[part]
    key = int(parts[-1]) if isinstance(parent, list) else parts[-1]
    if kind == "author":
        # Historical Ninjutsu is source evidence, independent of the author's current stat.
        suffix = re.search(r"\s*\(\s*Нин\s*=\s*[^)]+\)\s*$", str(parent[key]), re.I)
        parent[key] = entry["name"] + (suffix.group(0) if suffix else "")
        return
    parent[key] = entry.get("code", entry["name"]) if kind == "stat" else entry["name"]
    if kind == "item" and parts[0] == "inventory":
        if snapshot.get("schema_version") == 2:
            parent["catalog_name"] = entry["name"]
    if kind in {"combat", "social"} and parts[0] == "techniques":
        # Preserve personal acquisition status and progress; all shared mechanics come from the catalog.
        for field in set(parent) & set(entry) - {"status", "training_posts", "kind"}:
            value = entry[field]
            parent[field] = format(value.normalize(), "f") if isinstance(value, Decimal) else deepcopy(value)
