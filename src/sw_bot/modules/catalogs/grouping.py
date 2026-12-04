"""Group source references without guessing between conflicting catalog variants."""

import json
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation

_NUMERIC_FIELDS = {
    "activation_chakra_cost",
    "maintenance_chakra_cost",
    "maintenance_cost_override",
    "chakra_control_required",
}
_AUTHOR_FLAGS = {"requires_self", "requires_character"}


def _priority(reference):
    """Prefer learned technique details over references found on equipment."""
    path = reference.get("path", "")
    return not path.startswith("techniques."), path


def _fact(field, value):
    """Compare numeric mechanics as decimals and other metadata as canonical JSON."""
    if field in _NUMERIC_FIELDS and not isinstance(value, bool):
        try:
            number = Decimal(str(value))
            if number.is_finite():
                return "number", number
        except InvalidOperation:
            pass
    return "literal", json.dumps(value, sort_keys=True, ensure_ascii=False)


def _mechanics(metadata):
    """Extract only known mechanics, allowing descriptions from compatible sources to differ."""
    return {key: _fact(key, value) for key, value in metadata.items() if key != "description" and value is not None}


def _conflict(first, second):
    """Detect contradictory values for mechanics both sources explicitly provide."""
    return any(first[key] != second[key] for key in first.keys() & second.keys())


def _exact_identity(kind, metadata):
    """Build a stable identity while leaving author requirement flags available for merging."""
    values = {key: value for key, value in metadata.items() if kind != "author" or key not in _AUTHOR_FLAGS}
    return json.dumps(values, sort_keys=True, ensure_ascii=False)


def canonical_reference_metadata(references):
    """Merge compatible combat facts, retaining learned prose and explicit zeroes.

    Missing facts are unknown. Author requirements combine conservatively;
    other catalogs retain exact metadata equality.
    Raises ValueError if the references cannot represent one shared definition.
    """
    if not references:
        raise ValueError("No catalog references supplied.")
    ordered = sorted(references, key=_priority)
    first = ordered[0]
    if any((row["kind"], row["reference"]) != (first["kind"], first["reference"]) for row in ordered[1:]):
        raise ValueError("Catalog names or kinds differ.")
    metadata = deepcopy(first.get("metadata", {}))
    if first["kind"] != "combat":
        identity = _exact_identity(first["kind"], metadata)
        if any(_exact_identity(first["kind"], row.get("metadata", {})) != identity for row in ordered):
            raise ValueError("Catalog metadata differs.")
        if first["kind"] == "author":
            for flag in _AUTHOR_FLAGS:
                if any(flag in row.get("metadata", {}) for row in ordered):
                    metadata[flag] = any(row.get("metadata", {}).get(flag) is True for row in ordered)
        return metadata
    facts = _mechanics(metadata)
    for row in ordered[1:]:
        source = row.get("metadata", {})
        incoming = _mechanics(source)
        if _conflict(facts, incoming):
            raise ValueError("Known technique facts conflict.")
        facts.update(incoming)
        for key, value in source.items():
            if metadata.get(key) is None or key == "description" and not metadata.get(key):
                metadata[key] = deepcopy(value)
    return metadata


def _combat_groups(rows):
    """Keep ambiguous partial references separate from every conflicting variant."""
    signatures = {}
    for row in rows:
        facts = _mechanics(row.get("metadata", {}))
        signature = tuple(sorted(facts.items()))
        if signature not in signatures:
            signatures[signature] = {"facts": facts, "rows": []}
        signatures[signature]["rows"].append(row)
    variants = list(signatures.values())
    conflicts = [set() for _ in variants]
    for index, variant in enumerate(variants):
        for other in range(index):
            if _conflict(variant["facts"], variants[other]["facts"]):
                conflicts[index].add(other)
                conflicts[other].add(index)
    groups = defaultdict(list)
    for index, variant in enumerate(variants):
        # Equal conflict neighborhoods are mutually compatible and cannot make
        # an unknown rank/cost arbitrarily select one of several known values.
        groups[frozenset(conflicts[index])].extend(variant["rows"])
    return list(groups.values())


def group_references(references):
    """Return original anchor rows with paths and merged canonical_metadata.

    Original metadata and source rows remain unchanged. Existing moderator
    decisions stay separate even when their source facts are compatible.
    """
    buckets = defaultdict(list)
    for row in references:
        decision = json.dumps(row.get("resolution"), sort_keys=True, ensure_ascii=False)
        buckets[(row["kind"], row["reference"], decision)].append(row)
    grouped = []
    for (kind, _, _), rows in buckets.items():
        if kind == "combat":
            compatible = _combat_groups(rows)
        else:
            exact = defaultdict(list)
            for row in rows:
                exact[_exact_identity(kind, row.get("metadata", {}))].append(row)
            compatible = list(exact.values())
        for members in compatible:
            ordered = sorted(members, key=_priority)
            canonical = canonical_reference_metadata(ordered)
            grouped.append(
                {
                    **deepcopy(ordered[0]),
                    "paths": [row["path"] for row in ordered],
                    "canonical_metadata": canonical,
                    **(
                        {"allow_unlinked": not any(canonical.get(flag) for flag in _AUTHOR_FLAGS)}
                        if kind == "author"
                        else {}
                    ),
                }
            )
    return sorted(grouped, key=lambda row: (row["kind"], row["reference"], row["path"]))
