"""Questionnaire links remain typed and historical biography remains recoverable."""

import unittest

from sw_bot.application.errors import ApplicationValidationError
from sw_bot.modules.dossiers.contracts import DossierSnapshot
from sw_bot.modules.dossiers.editing import editable_fields, set_field
from sw_bot.modules.dossiers.parser import parse_dossier


class ProfileLinkContractTests(unittest.TestCase):
    def test_origin_posts_are_one_editable_multiline_field_and_biography_is_historical(self):
        snapshot = DossierSnapshot.from_dict({"profile": {"name": "Куби", "biography": "Архивный текст"}})
        paths = {field.path for field in editable_fields(snapshot)}
        self.assertIn("profile.origin_post_urls", paths)
        self.assertNotIn("profile.biography", paths)
        with self.assertRaises(ValueError):
            set_field(snapshot, "profile.origin_post_urls", "https://example.org/one\nhttps://example.org/two")
        updated = set_field(snapshot, "profile.origin_post_urls", "https://example.org/one")
        self.assertEqual(updated.profile["origin_post_urls"], ["https://example.org/one"])
        self.assertEqual(updated.profile["biography"], "Архивный текст")

    def test_new_links_survive_snapshot_round_trip_without_losing_legacy_text(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {
                    "name": "Куби",
                    "biography": "Старое полное описание.",
                    "questionnaire_url": "https://EXAMPLE.org:443/questionnaire#anchor",
                    "origin_post_urls": ["https://t.me/c/123/42", "https://t.me/c/123/43"],
                }
            }
        )
        self.assertEqual(snapshot.profile["questionnaire_url"], "https://example.org/questionnaire")
        self.assertEqual(snapshot.profile["origin_post_urls"], ["https://t.me/c/123/42", "https://t.me/c/123/43"])
        self.assertEqual(snapshot.profile["biography"], "Старое полное описание.")
        self.assertEqual(DossierSnapshot.from_dict(snapshot.to_dict()), snapshot)

    def test_old_snapshot_does_not_invent_links(self):
        snapshot = DossierSnapshot.from_dict(
            {"profile": {"name": "Тест", "biography": "https://example.org/old-biography"}}
        )
        self.assertIsNone(snapshot.profile["questionnaire_url"])
        self.assertEqual(snapshot.profile["origin_post_urls"], [])
        self.assertEqual(snapshot.profile["biography"], "https://example.org/old-biography")

    def test_import_recognizes_link_fields_as_profile_data(self):
        result = parse_dossier(
            "Имя: Куби\nАнкета: https://t.me/c/123/41\nПосты о происхождении: https://t.me/c/123/42\nhttps://t.me/c/123/43\nБиография: Исходная биография"
        )
        profile = result.candidates[0].profile
        self.assertEqual(profile["questionnaire_url"], "https://t.me/c/123/41")
        self.assertEqual(profile["origin_post_urls"], ["https://t.me/c/123/42", "https://t.me/c/123/43"])
        self.assertEqual(profile["biography"], "Исходная биография")
        self.assertEqual(result.candidates[0].unrecognized_blocks, ())

    def test_snapshot_rejects_non_url_or_unbounded_link_collections(self):
        for changes in [
            {"questionnaire_url": "javascript:alert(1)"},
            {"questionnaire_url": "https://example.org/a b"},
            {"origin_post_urls": "https://example.org/a"},
            {"origin_post_urls": [False]},
            {"origin_post_urls": [f"https://example.org/{n}" for n in range(11)]},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                DossierSnapshot.from_dict({"profile": changes})

    def test_url_normalizers_reject_controls_and_preserve_order_after_deduplication(self):
        from sw_bot.modules.characters.profile_links import normalize_origin_post_urls, normalize_questionnaire_url

        self.assertEqual(
            normalize_origin_post_urls(
                ["https://EXAMPLE.org:443/a#x", "https://example.org/a", "https://example.org/b"]
            ),
            ["https://example.org/a", "https://example.org/b"],
        )
        for value in [
            "https://example.org/a\nb",
            "https://example.org/\x00",
            "https://u:p@example.org/",
            "data:text/plain,test",
        ]:
            with self.subTest(value=value), self.assertRaises(ApplicationValidationError):
                normalize_questionnaire_url(value)
        with self.assertRaises(ApplicationValidationError):
            normalize_questionnaire_url(None, required=True)
        with self.assertRaises(ApplicationValidationError):
            normalize_origin_post_urls([], required=True)
