"""Explicit corrections for the technique used to prepare a sealed payload."""

import re
from collections.abc import Sequence

from sw_bot.messages import text as copy_text

from .contracts import DossierSnapshot
from .editing import set_field, set_inventory_extension


def set_sealing_operations(snapshot: DossierSnapshot, paths: Sequence[str], value: str) -> DossierSnapshot:
    """Initialize named operations without granting or replacing a carrier talent."""
    match = re.fullmatch(r"\s*(\S.*?)\s*\[([EDCBASЕДСВА])\]\s*", value, flags=re.I)
    if not match:
        raise ValueError(copy_text("dossiers.sealing_editing.set_sealing_operations.text_01"))
    name, rank = match.groups()
    rank = rank.upper().translate(str.maketrans({"Е": "E", "Д": "D", "С": "C", "В": "B", "А": "A"}))
    changed = snapshot
    for path in paths:
        parts = path.split(".")
        if (
            len(parts) != 4
            or parts[0] != "inventory"
            or not parts[1].isdigit()
            or parts[2:] != ["sealed_technique", "sealing_technique"]
        ):
            raise ValueError(copy_text("dossiers.sealing_editing.set_sealing_operations.text_02"))
        index = int(parts[1])
        if not 0 <= index < len(changed.inventory) or changed.inventory[index].get("sealed_technique") is None:
            raise ValueError(copy_text("dossiers.sealing_editing.set_sealing_operations.text_03"))
        if changed.inventory[index]["sealed_technique"]["sealing_technique"] is None:
            changed = set_inventory_extension(changed, index, "sealed_technique.sealing_technique", True)
        changed = set_field(changed, f"{path}.name", name.strip())
        changed = set_field(changed, f"{path}.rank", rank)
    return changed
