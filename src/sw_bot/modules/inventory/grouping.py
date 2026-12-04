"""Group identical inventory leaves while preserving the original instance links."""

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation


def _key(item: Mapping):
    """Build a comparison key that preserves distinct inventory facts."""
    return item.get("inventory_item_id") if item.get("inventory_item_id") is not None else item.get("key")


def _freeze(value):
    """Convert nested values to a stable hashable representation."""
    if isinstance(value, Mapping):
        return tuple((key, _freeze(part)) for key, part in sorted(value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(part) for part in value)
    return value


def _quantity(item: Mapping) -> Decimal | None:
    """Read the quantity used when grouping compatible inventory rows."""
    try:
        quantity = Decimal(str(item.get("quantity")))
        return quantity if quantity.is_finite() and quantity > 0 else None
    except InvalidOperation:
        return None


def group_inventory(items: Sequence[Mapping]) -> list[dict]:
    """Sum quantities only for matching leaves at the same exact placement."""
    parents = {
        item.get("parent_item_id") if item.get("parent_item_id") is not None else item.get("parent_key")
        for item in items
    } - {None}
    result, groups = [], {}
    for item in items:
        projected = dict(item)
        projected["_instance_ids"] = list(
            item.get("_instance_ids")
            or ([item["inventory_item_id"]] if item.get("inventory_item_id") is not None else [])
        )
        quantity = _quantity(item)
        # Storage and mount identities remain visible, including currently empty containers.
        container = (
            _key(item) in parents
            or item.get("is_container")
            or item.get("capacity") is not None
            or any(item.get(field) is not None for field in ("sealing_profile", "mount_host", "sealed_technique"))
        )
        if container or quantity is None:
            result.append(projected)
            continue
        characteristics = {
            key: value
            for key, value in projected.items()
            if key
            not in {
                "key",
                "inventory_item_id",
                "quantity",
                "source_request_id",
                "created_at",
                "updated_at",
                "usage",
                "is_stackable",
                "_instance_ids",
            }
        }
        if isinstance(characteristics.get("modifications"), (list, tuple)):
            characteristics["modifications"] = tuple(
                sorted(
                    (
                        (
                            _freeze(
                                {
                                    key: value
                                    for key, value in modification.items()
                                    if key
                                    not in {
                                        "inventory_item_id",
                                        "item_modification_id",
                                        "source_request_id",
                                        "created_at",
                                        "updated_at",
                                    }
                                }
                            )
                            if isinstance(modification, Mapping)
                            else _freeze(modification)
                        )
                        for modification in characteristics["modifications"]
                    ),
                    key=repr,
                )
            )
        signature = _freeze(characteristics)
        if signature in groups:
            groups[signature]["quantity"] = _quantity(groups[signature]) + quantity
            groups[signature]["_instance_ids"].extend(projected["_instance_ids"])
        else:
            groups[signature] = projected
            result.append(projected)
    return result
