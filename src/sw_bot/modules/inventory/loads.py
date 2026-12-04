"""Exact, persistence-free inventory weight and capacity projections."""

from collections import defaultdict
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_MASS_PER_PAPER_GRADE = {"sheet": 10, "medium": 100, "large": 500}
_CARGO_PERMISSIONS = ("allows_items", "allows_artifacts", "allows_characters", "allows_remains")
_MAX_LISTED_COMPARTMENTS = 100


def _number(value, *, positive=False):
    """Convert a nonnegative measurement without turning invalid input into zero."""
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() and (number > 0 if positive else number >= 0) else None


def _state(used=_ZERO, complete=True):
    """Create a usage subtotal with an explicit measurement completeness flag."""
    return {"used": used, "complete": complete}


def _sum(states):
    """Combine measurements in one pass, keeping the known part of partial loads."""
    used, complete = _ZERO, True
    for value in states:
        used += value["used"]
        complete = complete and value["complete"]
    return _state(used, complete)


def _product(first, second):
    """Multiply measured factors, marking the result incomplete if either is missing."""
    return _state(first * second) if first is not None and second is not None else _state(complete=False)


def _key(item):
    """Accept the database ID and the import draft key used by flat inventories."""
    return item.get("inventory_item_id") if item.get("inventory_item_id") is not None else item.get("key")


def _parent(item):
    """Return the parent reference in the database or import draft representation."""
    return item.get("parent_item_id") if item.get("parent_item_id") is not None else item.get("parent_key")


def _occupants(item):
    """Return current occupants, excluding released records and invalid entries."""
    return [
        row
        for row in item.get("contained_characters") or []
        if isinstance(row, Mapping) and row.get("released_at") is None
    ]


def _fixed(item, sealing):
    """Identify puppets and sealed remains whose fixed weight already includes their kit."""
    return bool(item.get("is_puppet") or item.get("puppet_assembly") or (sealing and item.get("is_remains")))


def _profiles(item, has_children):
    """Read catalog, legacy physical, and personal sealing capabilities for display."""
    catalog = item.get("container_profile")
    profiles = []
    if isinstance(catalog, Mapping):
        profiles.append({"capacity": item.get("capacity"), **catalog})
    elif item.get("is_container") or item.get("capacity") is not None or has_children:
        profiles.append(
            {
                "storage_kind": item.get("storage_kind") or "physical",
                "capacity": item.get("capacity"),
                "capacity_unit": item.get("capacity_unit") or "weight",
                "capacity_mode": "unbounded" if _fixed(item, True) else item.get("capacity_mode", "bounded"),
            }
        )
    personal = item.get("sealing_profile")
    if isinstance(personal, Mapping):
        capacity = personal.get("capacity")
        if capacity is None and personal.get("allows_techniques"):
            capacity = _MASS_PER_PAPER_GRADE.get(personal.get("equivalent_paper_grade"))
        profiles.append({**personal, "capacity": capacity, "storage_kind": "sealing", "capacity_unit": "weight"})
    return profiles


def _channel(kind, unit, load, capacity=None, mode="bounded", compartment=None):
    """Describe one independent capacity dimension and its optional limit."""
    # These independent capacity dimensions form the public annotation contract.
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    return {
        "kind": kind,
        "unit": unit,
        **load,
        "capacity": _number(capacity),
        "capacity_mode": mode,
        "compartment_index": compartment,
    }


def _slot_cost(item):
    """Prefer the installed component's recorded cost over its catalog default."""
    installation = item.get("installation") or {}
    component = item.get("component_profile") or {}
    value = installation.get("slot_cost")
    return _number(component.get("slot_cost") if value is None else value)


def _placement_group(row):
    """Return the storage mode and compartment, defaulting legacy rows to compartment one."""
    return row.get("placement_kind", "stored"), row.get("compartment_index") or 1


def _compartment_channels(item, profile, compartment, cargo, passenger_count, load):
    """Compute weight, projectiles, and occupant counts for one compartment."""
    # Compartment dimensions are independent even when they share the same cargo.
    # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    kind = "sealing" if profile.get("storage_kind") == "sealing" else "physical"
    unit = profile.get("capacity_unit", "weight")
    capacity = profile.get("capacity")
    unbounded_projectiles = profile.get("projectiles_are_unbounded")
    used, projectiles = [], []
    for index, target in cargo:
        factor = _number(target.get("projectiles_per_unit"), positive=True)
        if unit == "projectile" or (unbounded_projectiles and factor is not None):
            quantity = _number(target.get("quantity"), positive=True)
            destination = used if unit == "projectile" else projectiles
            destination.append(_product(quantity, factor))
        else:
            used.append(load(index, kind == "sealing"))
    used.append(_state(_HUNDRED * passenger_count))
    if kind == "sealing" and profile.get("allows_techniques") and item.get("sealed_technique"):
        measured_capacity = _number(capacity)
        used = [_state(measured_capacity) if measured_capacity is not None else _state(complete=False)]
    yield _channel(kind, unit, _sum(used), capacity, profile.get("capacity_mode", "bounded"), compartment)
    if unbounded_projectiles:
        yield _channel(kind, "projectile", _sum(projectiles), mode="unbounded", compartment=compartment)
    if profile.get("max_occupants") is not None:
        bodies = sum(bool(row.get("is_remains") or _fixed(row, False)) for _, row in cargo)
        yield _channel(
            "occupants",
            "character",
            _state(Decimal(bodies + passenger_count)),
            profile["max_occupants"],
            compartment=compartment,
        )


def _storage_channels(item, profiles, cargo, occupants, load):
    """Group items and passengers once so channel calculation scales with occupied slots."""
    if not profiles:
        return
    cargo_groups, passenger_counts = defaultdict(list), defaultdict(int)
    occupied = {1}
    for index, row in cargo:
        group = _placement_group(row)
        cargo_groups[group].append((index, row))
        occupied.add(group[1])
    for row in occupants:
        group = _placement_group(row)
        passenger_counts[group] += 1
        occupied.add(group[1])

    for profile in profiles:
        if (
            profile.get("allows_techniques")
            and profile.get("capacity") is None
            and not any(profile.get(field) for field in _CARGO_PERMISSIONS)
        ):
            continue
        placement = "sealed" if profile.get("storage_kind") == "sealing" else "stored"
        count = max(1, int(_number(profile.get("compartment_count", 1), positive=True) or 1))
        # For large profiles display occupied compartments and one representative empty slot.
        compartments = range(1, count + 1) if count <= _MAX_LISTED_COMPARTMENTS else sorted(occupied)
        for index in compartments:
            group = (placement, index)
            yield from _compartment_channels(
                item,
                profile,
                index if count > 1 else None,
                cargo_groups.get(group, ()),
                passenger_counts.get(group, 0),
                load,
            )


def _mount_channel(item, cargo):
    """Return used mounting slots from installations or a stored host subtotal."""
    host = item.get("mount_host") or item.get("puppet_assembly")
    if not isinstance(host, Mapping):
        return None
    mounted = [row for _, row in cargo if row.get("placement_kind") == "mounted"]
    slots = (
        _sum(_product(_slot_cost(row), Decimal(1)) for row in mounted)
        if mounted
        else _state(_number(host.get("slots_used", 0)) or _ZERO)
    )
    return _channel("mounts", "slot", slots, host.get("slot_capacity"))


def _carried_summary(items, roots):
    """Apply burden thresholds to carried roots only, including partial totals."""
    carried = []
    for index in roots:
        item = items[index]
        if item.get("is_deployed") or item.get("location") in {"storage", "equipped"}:
            continue
        if item.get("location") != "carried":
            carried.append(_state(complete=False))
            continue
        quantity = _number(item.get("quantity"), positive=True)
        carried.append(
            _state(_HUNDRED, quantity == 1) if _fixed(item, False) else _product(_number(item.get("weight")), quantity)
        )
    total = _sum(carried)
    burden = "immobile" if total["used"] > 200 else "slowed" if total["used"] > 100 else "normal"
    if not total["complete"] and burden == "normal":
        burden = "unknown"
    return {"carried": total, "burden": burden}


def annotate_inventory_usage(items: list[dict]) -> dict:
    """Replace only ``usage`` on flat DTOs and return carried load and burden.

    A load has a Decimal known subtotal (``used``) and ``complete`` flag. Missing
    measurements preserve the subtotal instead of turning unknown cargo into zero.
    Container load includes stored/mounted cargo; sealed cargo has no exterior load.
    Carried load counts only carried roots, excluding all worn and nested items.
    Concrete puppets and sealed bodies each include their entire kit in 100 units.
    """
    # Exterior weight and capacity share the same parent graph and load cache.
    # pylint: disable=too-many-locals
    by_key = {key: index for index, item in enumerate(items) if (key := _key(item)) is not None}
    children = defaultdict(list)
    roots = []
    for index, item in enumerate(items):
        parent_index = by_key.get(_parent(item))
        if parent_index is None:
            roots.append(index)
        else:
            children[parent_index].append(index)

    cache = {}
    occupants = [_occupants(item) for item in items]

    def load(index, sealing=False, path=frozenset()):
        """Memoize the exterior weight in each sealing context, with cycle and depth guards."""
        if index in path or len(path) >= 100:
            return _state(complete=False)
        token = (index, sealing)
        if token in cache:
            return cache[token]
        item = items[index]
        quantity = _number(item.get("quantity"), positive=True)
        if _fixed(item, sealing):
            result = _state(_HUNDRED, quantity == 1)
        else:
            own = _product(_number(item.get("weight")), quantity)
            cargo = [
                load(child, sealing, path | {index})
                for child in children[index]
                if items[child].get("placement_kind", "stored") != "sealed"
            ]
            passengers = sum(row.get("placement_kind", "stored") == "stored" for row in occupants[index])
            result = _sum([own, *cargo, _state(_HUNDRED * passengers)])
        cache[token] = result
        return result

    for index, item in enumerate(items):
        cargo = [(child, items[child]) for child in children[index]]
        profiles = _profiles(item, any(row.get("placement_kind", "stored") == "stored" for _, row in cargo))
        channels = list(_storage_channels(item, profiles, cargo, occupants[index], load))
        mounts = _mount_channel(item, cargo)
        if mounts is not None:
            channels.append(mounts)
        filling = item.get("sealed_technique")
        if filling or any(profile.get("allows_techniques") for profile in profiles):
            channels.append(_channel("techniques", "technique", _state(Decimal(bool(filling))), 1))
        item["usage"] = {
            "physical_weight": dict(load(index)),
            "sealing_weight": dict(load(index, True)),
            "channels": channels,
        }
    return _carried_summary(items, roots)
