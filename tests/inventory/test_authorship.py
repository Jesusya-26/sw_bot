"""Historical signatures remain independent of current character statistics."""

import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.inventory import authorship


class AuthorshipTests(unittest.IsolatedAsyncioTestCase):
    def test_only_explicit_valid_ninjutsu_is_parsed(self):
        for label, expected in (
            ("Бенико (Нин = 4,125)", Decimal("4.125")),
            ("Куби4 [nin = 0]", Decimal("0")),
            ("Someone 42", None),
            ("Someone (Нин = -3)", None),
            ("Someone (Нин = 1.2345)", None),
            (None, None),
        ):
            with self.subTest(label=label):
                self.assertEqual(authorship.parse_ninjutsu(label), expected)

    async def test_unlinked_signature_keeps_number_without_database_lookup(self):
        self.assertEqual(
            await authorship.snapshot_authorship(None, label="Бенико (Нин = 4)"),
            (None, Decimal("4")),
        )

    async def test_explicit_number_overrides_label_and_current_stat(self):
        self.assertEqual(
            await authorship.snapshot_authorship(None, character_id=7, label="Куби4 (Нин = 3)", ninjutsu="2.5"),
            (7, Decimal("2.5")),
        )

    async def test_known_author_captures_current_stat_only_when_number_missing(self):
        connection = SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: Decimal("6")))
        )
        self.assertEqual(await authorship.snapshot_authorship(connection, character_id=7), (7, Decimal("6")))

    async def test_invalid_explicit_number_is_rejected(self):
        for value in ("-1", "NaN", "Infinity", "10000000", "1.2345"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await authorship.snapshot_authorship(None, ninjutsu=value)

    async def test_linked_author_without_historical_or_current_number_is_rejected(self):
        connection = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None)))
        with self.assertRaises(ApplicationValidationError):
            await authorship.snapshot_authorship(connection, character_id=7)


if __name__ == "__main__":
    unittest.main()
