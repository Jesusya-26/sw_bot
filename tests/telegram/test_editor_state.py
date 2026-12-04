"""Persisted import forms remain independent of mutable database payloads."""

import unittest

from sw_bot.application.errors import ConflictError
from sw_bot.interfaces.telegram.editor.state import ImportState


class ImportStateTests(unittest.TestCase):
    def test_restoring_a_form_does_not_share_its_partially_entered_item(self):
        payload = {
            "draft_id": 12,
            "version": 7,
            "section_index": 6,
            "field_index": 1,
            "entry": {"key": "item-first", "name": "Кунай"},
            "target_item_index": None,
            "choices": [["На себе", "equipped"]],
        }
        state = ImportState.from_payload(payload)
        encoded = state.to_payload()
        encoded["entry"]["name"] = "Сюрикен"
        self.assertEqual(payload["entry"]["name"], "Кунай")
        self.assertEqual(state.addition.entry["name"], "Кунай")
        self.assertEqual(state.choices, (("На себе", "equipped"),))

    def test_corrupt_form_references_fail_with_a_public_stale_form_error(self):
        for payload in ({"draft_id": 1}, {"draft_id": -1, "version": 1}, {"draft_id": True, "version": 1}):
            with self.subTest(payload=payload), self.assertRaises(ConflictError):
                ImportState.from_payload(payload)


if __name__ == "__main__":
    unittest.main()
