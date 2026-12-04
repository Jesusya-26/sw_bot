"""Telegraph snapshots preserve evidence and identify catalog list entries."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from sw_bot.integrations.telegraph import load_article


class TelegraphCatalogTests(unittest.TestCase):
    def snapshot(self, content, **changes):
        page = {"path": "Test-01-01", "url": "https://telegra.ph/Test-01-01", "title": "Test", "content": content}
        page.update(changes)
        raw = json.dumps({"ok": True, "result": page}, ensure_ascii=False).encode("utf-8")
        with patch.object(Path, "read_bytes", return_value=raw):
            return load_article(Path("article.json"))

    def test_navigation_and_general_rules_are_preserved_but_not_entries(self):
        article = self.snapshot(
            [
                {"tag": "ul", "children": [{"tag": "li", "children": ["Navigation"]}]},
                {"tag": "p", "children": ["General rule"]},
                {"tag": "h3", "children": ["Equipment"]},
                {"tag": "ul", "children": [{"tag": "li", "children": ["Item", {"tag": "br"}, "Price: 10"]}]},
            ]
        )
        self.assertEqual(["3.0"], [unit.node_path for unit in article.units])
        self.assertEqual(("Equipment",), article.units[0].section)
        self.assertIn("General rule", article.full_text)
        self.assertIn("Navigation", article.full_text)
        self.assertEqual("Item\nPrice: 10", article.units[0].raw_text)

    def test_inline_spans_preserve_word_boundaries_and_mechanism_context(self):
        article = self.snapshot(
            [
                {"tag": "h3", "children": ["Puppets"]},
                {"tag": "h4", "children": ["Mechanisms"]},
                {"tag": "p", "children": ["Простые (1 слот):"]},
                {
                    "tag": "ul",
                    "children": [
                        {"tag": "li", "children": ["A ", {"tag": "strong", "children": ["whole"]}, " sentence"]}
                    ],
                },
            ]
        )
        self.assertEqual("A whole sentence", article.units[0].raw_text)
        self.assertEqual(("Puppets", "Mechanisms", "Простые (1 слот):"), article.units[0].section)

    def test_content_hash_ignores_view_counter_but_detects_changed_rules(self):
        content = [{"tag": "p", "children": ["Rule"]}]
        first = self.snapshot(content, views=1)
        second = self.snapshot(content, views=2)
        changed = self.snapshot([{"tag": "p", "children": ["New rule"]}])
        self.assertEqual(first.content_sha256, second.content_sha256)
        self.assertNotEqual(first.raw_sha256, second.raw_sha256)
        self.assertNotEqual(first.content_sha256, changed.content_sha256)

    def test_failed_or_inconsistent_api_response_is_rejected(self):
        with self.assertRaises(ValueError):
            self.snapshot([], url="https://example.com/Test-01-01")
