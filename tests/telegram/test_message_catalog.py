"""Editable copy keeps template arguments literal and card headings consistent."""

import ast
import unittest
from pathlib import Path
from string import Formatter

from sw_bot.interfaces.telegram.style import card, card_blocks, formatted_parts
from sw_bot.messages import catalog, text


class MessageCatalogTests(unittest.TestCase):
    def test_catalog_contains_only_text_and_valid_templates(self):
        from string import Formatter

        for key, value in catalog().items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(value, str)
            if key.endswith(".example"):
                self.assertTrue(value)
            list(Formatter().parse(value))

    def test_dynamic_values_are_not_evaluated_or_interpreted_as_markup(self):
        value = "<b>{name}</b> & чужое имя"
        rendered = text("common.template_example", name=value)
        self.assertEqual(rendered, "Персонаж: " + value)
        part = formatted_parts(card("Досье", rendered))[0]
        self.assertIn(value, part["text"])
        self.assertTrue(all(entity.offset < part["text"].index(value) for entity in part["entities"]))

    def test_cards_always_have_one_icon_and_bold_heading(self):
        for rendered in (
            card("Досье", "Текст"),
            card("Досье", "Текст", icon="👤"),
            card_blocks("Техники", ["Текст"]),
            card("📋 Досье", "Текст"),
        ):
            heading = rendered.splitlines()[0]
            self.assertFalse(heading[0].isalnum())
            self.assertNotIn("📋 📋", heading)
            self.assertEqual(formatted_parts(rendered)[0]["entities"][0].type, "bold")

    def test_unknown_key_and_missing_argument_fail_loudly(self):
        with self.assertRaises(KeyError):
            text("missing.key")
        with self.assertRaises(KeyError):
            text("common.template_example", wrong="x")

    def test_every_call_uses_an_existing_key_and_matching_placeholders(self):
        root = Path(__file__).resolve().parents[2] / "src/sw_bot"
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.JoinedStr):
                    for fragment in node.values:
                        if isinstance(fragment, ast.Constant) and isinstance(fragment.value, str):
                            self.assertNotIn("copy_text(", fragment.value, f"{path}:{node.lineno}")
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "copy_text":
                    continue
                self.assertIsInstance(node.args[0], ast.Constant, str(path))
                key = node.args[0].value
                self.assertTrue(key in catalog(), f"Unknown message {key}: {path}:{node.lineno}")
                if not node.keywords:
                    continue
                fields, pending = set(), [catalog()[key]]
                while pending:
                    for _, field, spec, _ in Formatter().parse(pending.pop()):
                        if field is not None:
                            fields.add(field)
                        if spec:
                            pending.append(spec)
                self.assertEqual(fields, {arg.arg for arg in node.keywords}, f"{path}:{node.lineno} {key}")
