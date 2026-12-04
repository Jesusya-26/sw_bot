"""Keep independently reviewed archives separate while rejecting invalid actual snapshots."""

import unittest
from pathlib import Path
from uuid import uuid4

from sw_bot.modules.catalogs.import_contract import load_bundle

ROOT = Path(__file__).resolve().parents[2]


class CatalogSourcePartitionTests(unittest.TestCase):
    def test_malformed_snapshot_is_not_ignored_alongside_a_valid_source(self):
        folder = ROOT / "dist/catalog-source-tests" / uuid4().hex
        sources, annotations = folder / "sources", folder / "annotations"
        sources.mkdir(parents=True)
        annotations.mkdir()
        valid_source = sources / "Socialnye-tehniki-08-25.json"
        valid_annotation = annotations / "social-techniques.json"
        malformed_source = sources / "invalid-snapshot.json"
        valid_source.write_bytes((ROOT / "data/catalogs/sources" / valid_source.name).read_bytes())
        valid_annotation.write_bytes((ROOT / "data/catalogs/annotations" / valid_annotation.name).read_bytes())
        malformed_source.write_text("{}", encoding="utf-8")
        try:
            with self.assertRaisesRegex(ValueError, "successful Telegraph API response"):
                load_bundle(sources, annotations)
        finally:
            for path in (valid_source, valid_annotation, malformed_source):
                path.unlink(missing_ok=True)
            sources.rmdir()
            annotations.rmdir()
            folder.rmdir()


if __name__ == "__main__":
    unittest.main()
