"""Confirmed puppet thread limits and sealing loads without persistence concerns."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal


def modification_properties(modification_type: str, properties: dict | None) -> dict:
    """Project fixed craft semantics without changing preserved source properties."""
    result = dict(properties or {})
    if modification_type == "craft":
        result.update(permanent=True, power_multiplier="0.5")
    return result


def _validate_count(value: int) -> None:
    """Require a nonnegative integer and reject booleans as counts."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Count must be a nonnegative integer.")


def supported_slots(threads: int) -> int:
    """Return the slots supported by a nonnegative number of chakra threads."""
    _validate_count(threads)
    return 0 if threads == 0 else 5 + 3 * (threads - 1)


def required_threads(slots: int) -> int:
    """Return the fewest chakra threads supporting the requested slots."""
    _validate_count(slots)
    # For integer slots, ceil((slots - 2) / 3) equals slots // 3.
    return 0 if slots == 0 else max(1, slots // 3)


def _validate_decimal(value: Decimal, name: str, *, positive: bool = False) -> None:
    """Require an exact, finite decimal in the allowed weight range."""
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or (positive and value == 0):
        raise ValueError(f"{name} must be a finite {'positive' if positive else 'nonnegative'} Decimal.")


@dataclass(frozen=True)
class LoadNode:
    """A concrete target and its physical contents, independent of ownership."""

    kind: Literal["item", "character", "remains", "puppet"]
    unit_weight: Decimal | None = None
    quantity: Decimal = Decimal(1)
    contents: tuple["LoadNode", ...] = ()

    def __post_init__(self) -> None:
        """Enforce supported load-node kinds and valid item weight and quantity."""
        if self.kind not in ("item", "character", "remains", "puppet"):
            raise ValueError("Unsupported sealing target kind.")
        _validate_decimal(self.quantity, "Quantity", positive=True)
        if self.unit_weight is not None:
            _validate_decimal(self.unit_weight, "Unit weight")
        if self.kind != "item" and self.quantity != 1:
            raise ValueError("Concrete sealing targets must have quantity 1.")


def _node_load(node: LoadNode) -> Decimal:
    """Compute the effective weight of a node, treating fixed-weight cargo as one unit."""
    if node.kind != "item":
        return Decimal(100)
    if node.unit_weight is None:
        raise ValueError("An item needs a known unit weight to calculate its sealing load.")
    return node.unit_weight * node.quantity + sealing_load(node.contents)


def sealing_load(nodes: Iterable[LoadNode]) -> Decimal:
    """Sum target loads, including fixed targets' contents in their 100 units."""
    return sum((_node_load(node) for node in nodes), Decimal(0))
