"""Build a narrow, validated atlas release from a version 3 editor export."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from sw_bot.modules.world_map.release import MAP_ID, SCHEMA_VERSION, content_revision, interior_path

_CELL_FIELDS = (
    "q",
    "r",
    "surface",
    "relief",
    "biome",
    "water",
    "elevation",
    "depth",
    "territoryId",
    "rivers",
    "feature",
    "name",
)
_DIRECTIONS = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))
_CELL_CATEGORIES = {
    "surface": ("land", "water"),
    "relief": ("lowland", "hills", "plateau", "mountains", "cliffs", "volcano", "bed"),
    "biome": (
        None,
        "plains",
        "forest",
        "coniferous",
        "jungle",
        "steppe",
        "savanna",
        "desert",
        "rocky",
        "tundra",
        "snow",
        "swamp",
        "farmland",
    ),
    "water": ("none", "ocean", "sea", "lake", "pond"),
    "feature": ("none", "spring", "waterfall", "oasis", "ruins", "settlement", "base", "cave"),
}
_BUILDINGS = (
    "none",
    "headquarters",
    "house",
    "academy",
    "hospital",
    "barracks",
    "training",
    "market",
    "warehouse",
    "workshop",
    "forge",
    "farm",
    "mine",
    "tower",
    "gate",
    "wall",
    "road",
    "port",
    "shrine",
)
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_INTERIOR_RADIUS = 2
# Larger cells preserve the footprint of the former radius-four plan.
_INTERIOR_HEX_SIZE = 39
# Base height and maximum local variation, in metres above sea level.
_RELIEF_ALTITUDES = {
    "lowland": (140, 25),
    "hills": (460, 45),
    "plateau": (850, 60),
    "mountains": (2100, 120),
    "cliffs": (700, 55),
    "volcano": (2700, 135),
}


def _require(condition: bool, detail: str) -> None:
    """Report publication errors without echoing arbitrary editor fields."""
    if not condition:
        raise ValueError(detail)


def _record(value, label: str) -> dict:
    """Read an object from the editor document."""
    _require(isinstance(value, dict), f"Invalid {label}")
    return value


def _array(value, limit: int, label: str) -> list:
    """Read a collection within the editor's size limit."""
    _require(isinstance(value, list) and len(value) <= limit, f"Invalid {label}")
    return value


def _number(value, minimum: float, maximum: float, label: str) -> None:
    """Require a finite JSON number in the editor's range."""
    _require(
        isinstance(value, (int, float)) and not isinstance(value, bool) and minimum <= value <= maximum,
        f"Invalid {label}",
    )


def _integer(value, minimum: int, maximum: int, label: str) -> None:
    """Require an integer without coercing JSON booleans."""
    _require(isinstance(value, int) and not isinstance(value, bool) and minimum <= value <= maximum, f"Invalid {label}")


def _text(value, label: str, *, allow_empty: bool = False) -> None:
    """Check renderable labels without stripping their original spacing."""
    _require(isinstance(value, str) and len(value) <= 120 and (allow_empty or bool(value.strip())), f"Invalid {label}")


def _project_hex(value) -> dict:
    """Preserve the exact world radius, origin and scale in renderer units."""
    hex_data = _record(value, "world hex geometry")
    _require(hex_data["orientation"] == "pointy" and hex_data["coordinates"] == "axial", "Unsupported hex geometry")
    _number(hex_data["radius"], 2, 100, "hex radius")
    _number(hex_data["metersPerUnit"], 0.01, 1e6, "world scale")
    origin = _record(hex_data["origin"], "hex origin")
    for axis in ("x", "y"):
        _number(origin[axis], -1e6, 1e6, f"hex origin {axis}")
    return {
        **{key: hex_data[key] for key in ("orientation", "coordinates", "radius", "metersPerUnit")},
        "origin": {axis: origin[axis] for axis in ("x", "y")},
    }


def _project_cell(value, territory_ids: set[str]) -> dict:
    """Copy only fields used by the map while validating their renderable values."""
    record = _record(value, "cell")
    cell = {field: record[field] for field in _CELL_FIELDS}
    _integer(cell["q"], -1000, 1000, "cell q coordinate")
    _integer(cell["r"], -500, 500, "cell r coordinate")
    _number(cell["elevation"], -500, 9000, "elevation")
    _number(cell["depth"], 0, 12000, "depth")
    _text(cell["name"], "cell name", allow_empty=True)
    for field, choices in _CELL_CATEGORIES.items():
        _require(cell[field] in choices, f"Invalid cell {field}")
    territory_id = cell["territoryId"]
    _require(
        territory_id is None or isinstance(territory_id, str) and territory_id in territory_ids, "Unknown territory"
    )
    _require(isinstance(cell["rivers"], list) and len(cell["rivers"]) == 6, "Invalid river edges")
    for width in cell["rivers"]:
        _integer(width, 0, 3, "river width")
    if cell["surface"] == "land":
        _require(
            cell["biome"] is not None and cell["relief"] != "bed" and cell["water"] == "none" and cell["depth"] == 0,
            "Invalid land cell",
        )
    else:
        _require(
            cell["biome"] is None and cell["relief"] == "bed" and cell["water"] != "none" and cell["depth"] > 0,
            "Invalid water cell",
        )
    return cell


def _level_land(cell: dict) -> dict:
    """Keep relief within its elevation band without flattening every land tile."""
    if cell["surface"] == "water":
        return cell
    base, variation = _RELIEF_ALTITUDES[cell["relief"]]
    q, r = cell["q"], cell["r"]
    # Two triangular waves produce a stable, gradual local variation.
    wave = abs((2 * q + r) % 16 - 8) + abs((q - 3 * r) % 16 - 8) - 8
    return {**cell, "elevation": base + round(variation * wave / 8)}


def inherit_land_terrain(cell: dict, parent: dict) -> dict:
    """Keep local water and features while inheriting the surrounding land."""
    if cell["surface"] == "water":
        return {**cell}
    return {**cell, **{field: parent[field] for field in ("relief", "biome", "elevation")}}


def _check_rivers(cells: dict[tuple[int, int], dict]) -> None:
    """Reject disconnected edges without moving or normalizing any river."""
    for (q, r), cell in cells.items():
        for index, ((dq, dr), width) in enumerate(zip(_DIRECTIONS, cell["rivers"], strict=True)):
            if width:
                neighbor = cells.get((q + dq, r + dr))
                _require(
                    neighbor is not None and neighbor["rivers"][(index + 3) % 6] == width,
                    f"Disconnected river at {q},{r} on edge {index}",
                )


def _project_world_cells(raw, territory_ids: set[str]) -> dict[tuple[int, int], dict]:
    """Require a complete rectangle in the source editor's offset bounds."""
    bounds = _record(raw["bounds"], "world bounds")
    min_col, max_col, min_row, max_row = (bounds[key] for key in ("minCol", "maxCol", "minRow", "maxRow"))
    for value in (min_col, max_col, min_row, max_row):
        _integer(value, -500, 500, "world bound")
    values = _array(raw["cells"], 40000, "world cells")
    _require(min_col <= max_col and min_row <= max_row, "Invalid world bounds")
    _require(len(values) == (max_col - min_col + 1) * (max_row - min_row + 1), "World cells do not fill the bounds")
    cells = {}
    for value in values:
        cell = _project_cell(value, territory_ids)
        q, r = cell["q"], cell["r"]
        _require((q, r) not in cells, f"Duplicate cell at {q},{r}")
        _require(min_col <= q + r // 2 <= max_col and min_row <= r <= max_row, f"Cell outside world bounds at {q},{r}")
        cells[q, r] = cell
    _check_rivers(cells)
    return cells


def _public_territories(values) -> dict[str, dict]:
    """Project unique territory labels, categories and colors."""
    territories = {}
    for value in _array(values, 256, "territories"):
        record = _record(value, "territory")
        territory = {field: record[field] for field in ("id", "name", "kind", "color")}
        identifier = territory["id"]
        _require(isinstance(identifier, str) and bool(MAP_ID.fullmatch(identifier)), "Invalid territory id")
        _require(identifier not in territories, f"Duplicate territory {identifier}")
        _text(territory["name"], "territory name")
        _require(territory["kind"] in ("country", "neutral", "disputed"), "Invalid territory kind")
        color = territory["color"]
        _require(isinstance(color, str) and bool(_COLOR.fullmatch(color)), "Invalid territory color")
        territories[identifier] = territory
    return territories


def _interior(value, village: dict, parent: dict) -> dict:
    """Project the central nineteen-cell hex on the village's world terrain."""
    data = _record(value, "village interior")
    _integer(data["radius"], 4, 4, "village grid radius")
    _number(data["metersPerUnit"], 0.1, 100, "village scale")
    values = _record(data["cells"], "village cells")
    _require(len(values) == 61, "A village interior requires 61 cells")
    cells = {}
    for key, record in values.items():
        cell = _project_cell(record, set())
        q, r = cell["q"], cell["r"]
        _require(key == f"{q},{r}" and max(abs(q), abs(r), abs(q + r)) <= 4, "Invalid village cell coordinate")
        building, condition = record["building"], record["condition"]
        _require(building in _BUILDINGS, "Invalid building")
        _require(condition in ("active", "construction", "ruined"), "Invalid building condition")
        _require(cell["surface"] == "land" or building == "none", "Building requires a land cell")
        cells[q, r] = {**cell, "building": building, "condition": condition}
    _check_rivers(cells)
    _require(cells[0, 0]["surface"] == "land", "The Kage residence requires a central land cell")
    retained = {
        (q, r): inherit_land_terrain(cell, parent)
        for (q, r), cell in cells.items()
        if max(abs(q), abs(r), abs(q + r)) <= _INTERIOR_RADIUS
    }
    for (q, r), cell in retained.items():
        cell["rivers"] = [
            width if (q + dq, r + dr) in retained else 0
            for width, (dq, dr) in zip(cell["rivers"], _DIRECTIONS, strict=True)
        ]
        if (q, r) == (0, 0):
            cell["building"] = "headquarters"
        elif cell["building"] == "headquarters":
            cell["building"] = "none"
    return {
        "village": village,
        "hex": {
            "orientation": "pointy",
            "coordinates": "axial",
            "radius": _INTERIOR_HEX_SIZE,
            "origin": {"x": 0, "y": 0},
            "metersPerUnit": data["metersPerUnit"],
        },
        "cells": list(retained.values()),
        "territories": [],
    }


def _project_villages(values, territories, cells) -> tuple[list[dict], dict[str, dict]]:
    """Keep world markers free of interior data and skip non-village editor objects."""
    markers = {f"{q},{r}": cell for (q, r), cell in cells.items() if cell["surface"] == "land"}
    villages, interiors = {}, {}
    for value in _array(values, 512, "organizations"):
        record = _record(value, "organization")
        if record["kind"] != "village" or record["cell"] is None:
            continue
        village = {key: record[key] for key in ("id", "name", "status", "territoryId", "cell")}
        identifier, point, territory_id = village["id"], village["cell"], village["territoryId"]
        _require(isinstance(identifier, str) and bool(MAP_ID.fullmatch(identifier)), "Invalid village id")
        _require(identifier not in villages, f"Duplicate village {identifier}")
        _require(isinstance(point, str) and point in markers, f"Village {identifier} needs its own land cell")
        _require(
            territory_id is None or isinstance(territory_id, str) and territory_id in territories,
            f"Unknown territory for village {identifier}",
        )
        _require(village["status"] in ("active", "ruined", "inactive"), "Invalid village status")
        _text(village["name"], "village name")
        parent = markers.pop(point)
        villages[identifier] = village
        if record.get("interior") is not None:
            interiors[identifier] = _interior(record["interior"], village, parent)
    return list(villages.values()), interiors


def _encode(document: dict) -> bytes:
    """Produce deterministic UTF-8 bytes for all published files."""
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _project(source: bytes) -> tuple[dict, dict[str, bytes]]:
    """Validate the complete export and build the manifest and immutable plan files."""
    _require(len(source) <= 60_000_000, "Editor export exceeds 60 MB")
    raw = _record(json.loads(source), "editor export")
    _require(
        raw.get("format") == "shinobi-way-hex-map" and raw.get("version") == 3, "Expected a version 3 atlas export"
    )
    territories = _public_territories(raw["territories"])
    cells = {key: _level_land(cell) for key, cell in _project_world_cells(raw, set(territories)).items()}
    villages, interiors = _project_villages(raw["organizations"], territories, cells)
    world = {
        "hex": _project_hex(raw["hex"]),
        "cells": list(cells.values()),
        "territories": list(territories.values()),
        "villages": villages,
    }
    plans = {village_id: _encode(interior) for village_id, interior in interiors.items()}
    references = {village_id: hashlib.sha256(data).hexdigest() for village_id, data in plans.items()}
    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "sourceSha256": hashlib.sha256(source).hexdigest(),
        "revision": content_revision(world, references),
        "world": world,
        "interiors": references,
    }
    return manifest, plans


def _replace_file(path: Path, data: bytes) -> None:
    """Write a complete file on the same volume before replacing its destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
            pending = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def publish(source: Path, output: Path, *, check: bool = False) -> str:
    """Prepare all plans before atomically replacing the manifest that references them."""
    _require(source.resolve() != output.resolve(), "Choose a different path for the release")
    try:
        manifest, plans = _project(source.read_bytes())
    except KeyError as exc:
        raise ValueError(f"Missing field {exc.args[0]}") from None
    for village_id, data in plans.items():
        path = interior_path(output, village_id, manifest["interiors"][village_id])
        if check or path.exists():
            _require(path.read_bytes() == data, f"Packaged plan differs for {village_id}")
        else:
            _replace_file(path, data)
    if check:
        _require(output.read_bytes() == _encode(manifest), "Packaged release differs from this editor export")
    else:
        _replace_file(output, _encode(manifest))
    return manifest["revision"]
