"""Validate reproducible publication from the editor's native export format."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sw_bot.modules.world_map import release


def _cell(q, r, rivers=None):
    return {
        "q": q,
        "r": r,
        "surface": "land",
        "relief": "lowland",
        "biome": "forest",
        "water": "none",
        "elevation": 100,
        "depth": 0,
        "territoryId": "fire",
        "rivers": rivers or [0, 0, 0, 0, 0, 0],
        "feature": "none",
        "name": "",
        "notes": "Внутренняя заметка",
    }


def _export():
    return {
        "format": "shinobi-way-hex-map",
        "version": 3,
        "name": "Карта",
        "source": {"label": "Служебное описание"},
        "bounds": {"minCol": 0, "maxCol": 1, "minRow": 0, "maxRow": 0},
        "hex": {
            "orientation": "pointy",
            "coordinates": "axial",
            "radius": 25,
            "origin": {"x": 47.5, "y": 65},
            "metersPerUnit": 1000,
        },
        "cells": [_cell(0, 0, [3, 0, 0, 0, 0, 0]), _cell(1, 0, [0, 0, 0, 3, 0, 0])],
        "territories": [{"id": "fire", "name": "Страна Огня", "kind": "country", "color": "#d9816d"}],
        "organizations": [
            {
                "id": "konoha",
                "name": "Коноха",
                "kind": "village",
                "symbol": "КН",
                "status": "active",
                "territoryId": "fire",
                "cell": "0,0",
                "interior": {
                    "radius": 4,
                    "metersPerUnit": 1,
                    "cells": {
                        f"{q},{r}": {**_cell(q, r), "territoryId": None, "building": "none", "condition": "active"}
                        for r in range(-4, 5)
                        for q in range(-4, 5)
                        if abs(q + r) <= 4
                    },
                },
            }
        ],
    }


class AtlasPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "editor.json"
        self.output = Path(temporary.name) / "release.json"
        self.export = _export()

    def run_publisher(self, *args):
        self.source.write_text(json.dumps(self.export, ensure_ascii=False), encoding="utf-8")
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "sw_bot.interfaces.cli.world_map",
                str(self.source),
                "--output",
                str(self.output),
                *args,
            ],
            check=False,
            capture_output=True,
        )

    def test_repeated_publication_preserves_geometry_and_strips_editor_metadata(self):
        published = self.run_publisher()
        self.assertEqual(0, published.returncode, published.stderr.decode(errors="replace"))
        first = self.output.read_bytes()
        checked = self.run_publisher("--check")
        self.assertEqual(0, checked.returncode, checked.stderr.decode(errors="replace"))
        self.assertEqual(first, self.output.read_bytes())
        snapshot = json.loads(first)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), snapshot["sourceSha256"])
        self.assertEqual(self.export["hex"], snapshot["world"]["hex"])
        self.assertEqual([3, 0, 0, 0, 0, 0], snapshot["world"]["cells"][0]["rivers"])
        self.assertEqual("0,0", snapshot["world"]["villages"][0]["cell"])
        plan_digest = snapshot["interiors"]["konoha"]
        self.assertTrue(isinstance(plan_digest, str), "The manifest should contain a digest reference")
        plan_path = self.output.parent / "villages" / f"konoha-{plan_digest}.json"
        plan_bytes = plan_path.read_bytes()
        self.assertEqual(plan_digest, hashlib.sha256(plan_bytes).hexdigest())
        cells = json.loads(plan_bytes)["cells"]
        self.assertEqual(19, len(cells))
        self.assertEqual(
            {(q, r) for q in range(-2, 3) for r in range(-2, 3) if abs(q + r) <= 2},
            {(cell["q"], cell["r"]) for cell in cells},
        )
        self.assertEqual([(0, 0)], [(cell["q"], cell["r"]) for cell in cells if cell["building"] == "headquarters"])
        self.assertNotIn(b'"building"', first)
        self.assertNotIn(b'"interior"', first)
        self.assertNotIn(b'"notes"', first)
        self.assertNotIn(b'"notes"', plan_bytes)
        self.assertNotIn(b'"source"', first)

    def test_invalid_export_cannot_replace_the_current_release(self):
        published = self.run_publisher()
        self.assertEqual(0, published.returncode, published.stderr.decode(errors="replace"))
        first = self.output.read_bytes()
        self.export["cells"][1]["rivers"][3] = 0
        rejected = self.run_publisher()
        self.assertNotEqual(0, rejected.returncode)
        self.assertIn(b"river", rejected.stderr)
        self.assertEqual(first, self.output.read_bytes())

    def test_renderable_changes_produce_a_new_revision(self):
        published = self.run_publisher()
        self.assertEqual(0, published.returncode, published.stderr.decode(errors="replace"))
        with patch.object(release, "RELEASE_PATH", self.output):
            former = release.current_release()["revision"]
            former_plans = list((self.output.parent / "villages").glob("konoha-*.json"))
            self.assertEqual(1, len(former_plans))
            self.export["organizations"][0]["interior"]["cells"]["1,0"]["building"] = "market"
            self.assertNotEqual(0, self.run_publisher("--check").returncode)
            self.assertEqual(former, release.current_release()["revision"])
            published = self.run_publisher()
            self.assertEqual(0, published.returncode, published.stderr.decode(errors="replace"))
            self.assertNotEqual(former, release.current_release()["revision"])
            self.assertTrue(former_plans[0].is_file())

    def test_interiors_inherit_normalized_world_terrain_and_preserve_local_water(self):
        land, water = self.export["cells"]
        land.update(elevation=1500, rivers=[0] * 6)
        water.update(surface="water", relief="bed", biome=None, water="lake", elevation=190, depth=20, rivers=[0] * 6)
        cells = self.export["organizations"][0]["interior"]["cells"]
        cells["1,0"].update(relief="mountains", biome="snow", elevation=100)
        cells["-1,0"].update(surface="water", relief="bed", biome=None, water="pond", elevation=120, depth=3)
        published = self.run_publisher()
        self.assertEqual(0, published.returncode, published.stderr.decode(errors="replace"))
        with patch.object(release, "RELEASE_PATH", self.output):
            manifest = release.current_release()
            land, water = manifest["world"]["cells"]
            self.assertTrue(115 <= land["elevation"] <= 165)
            self.assertEqual(190, water["elevation"])
            plan = release.read_interior("konoha", manifest["interiors"]["konoha"])
            for cell in plan["cells"]:
                if (cell["q"], cell["r"]) == (-1, 0):
                    self.assertEqual(
                        ("bed", None, 120, 3), (cell["relief"], cell["biome"], cell["elevation"], cell["depth"])
                    )
                else:
                    self.assertEqual(
                        (land["relief"], land["biome"], land["elevation"]),
                        (cell["relief"], cell["biome"], cell["elevation"]),
                    )
