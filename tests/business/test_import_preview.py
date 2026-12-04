"""Current draft checks must not replay semantic errors from the original parse."""

import unittest
from copy import deepcopy
from dataclasses import asdict

from sw_bot.modules.dossiers.contracts import DossierSnapshot, ImportIssue, validate_snapshot
from sw_bot.modules.dossiers.service import DossierImportService


def personal_carrier_snapshot():
    """Build a fictional carrier with approval fields intentionally unconfirmed."""
    return DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"},
            "features": [{"key": "talent", "name": "Личная печать", "feature_type": "unique_talent"}],
            "inventory": [
                {
                    "key": "carrier",
                    "name": "Тестовый клинок",
                    "quantity": "1",
                    "location": "carried",
                    "sealing_profile": {
                        "allowed_character": "self",
                        "capacity_mode": "bounded",
                        "compartment_count": 1,
                        "allows_items": False,
                        "allows_artifacts": False,
                        "allows_characters": False,
                        "allows_remains": False,
                        "allows_techniques": True,
                        "supports_stasis": False,
                        "max_technique_rank": "C",
                    },
                    "sealed_technique": {"technique": {"name": "Тестовая атака", "rank": "C"}},
                }
            ],
        }
    )


def draft_for(snapshot, *, issues=(), candidates=(), selected=0):
    return {
        "payload": {
            "snapshot": snapshot.to_dict(),
            "source_ids": [1],
            "issues": [asdict(issue) for issue in issues],
            "candidates": [candidate.to_dict() for candidate in candidates],
            "selected": selected,
        }
    }


def keyed_snapshot(inventory_keys=("bag", "kunai", "katana"), feature_keys=()):
    """Keep source identities while allowing rows to be reordered or removed."""
    return DossierSnapshot.from_dict(
        {
            "schema_version": 2,
            "profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"},
            "inventory": [{"key": key, "name": key, "quantity": "1", "location": "carried"} for key in inventory_keys],
            "features": [{"key": key, "name": key} for key in feature_keys],
        }
    )


class ImportPreviewTests(unittest.TestCase):
    """Exercise the shared pure projection used by preview and submission."""

    # pylint: disable=protected-access

    def test_current_approval_requirements_are_visible_without_blocking_submission(self):
        snapshot = personal_carrier_snapshot()

        preview = DossierImportService._preview(draft_for(snapshot))

        self.assertTrue(preview.can_submit)
        self.assertEqual(
            {
                "inventory.0.sealing_profile.source_feature_key",
                "inventory.0.sealing_profile.carrier_size_class",
                "inventory.0.sealing_profile.equivalent_paper_grade",
                "inventory.0.sealed_technique.sealing_technique",
            },
            {issue.path for issue in preview.issues},
        )
        self.assertFalse(any(issue.blocking for issue in preview.issues))

    def test_corrected_approval_fields_do_not_replay_original_parse_warnings(self):
        original = personal_carrier_snapshot()
        parsed_issues = validate_snapshot(original, for_approval=True)
        corrected = original.to_dict()
        profile = corrected["inventory"][0]["sealing_profile"]
        profile.update(source_feature_key="talent", carrier_size_class="small", equivalent_paper_grade="sheet")
        corrected["inventory"][0]["sealed_technique"]["sealing_technique"] = {
            "name": "Запечатывание атакующих техник",
            "rank": "C",
        }
        draft = draft_for(DossierSnapshot.from_dict(corrected), issues=parsed_issues, candidates=(original,))
        saved_payload = deepcopy(draft["payload"])

        preview = DossierImportService._preview(draft)

        self.assertEqual((), preview.issues)
        self.assertTrue(preview.can_submit)
        self.assertEqual(saved_payload, draft["payload"])

    def test_structural_issue_stays_blocking_without_semantic_warning_duplicates(self):
        snapshot = DossierSnapshot.from_dict(
            {"profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin", "age": -1}}
        )
        original_issues = validate_snapshot(snapshot, for_approval=True)

        preview = DossierImportService._preview(draft_for(snapshot, issues=original_issues))

        self.assertFalse(preview.can_submit)
        self.assertEqual(1, len(preview.issues))
        self.assertEqual("profile.age", preview.issues[0].path)
        self.assertTrue(preview.issues[0].blocking)

    def test_selected_source_diagnostics_are_normalized_and_deduplicated(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"},
                "unrecognized_blocks": ["В спорном контейнере:"],
            }
        )
        ambiguity = ImportIssue("ambiguous_container", "candidates.1.inventory", "Выберите контейнер.", True)
        issues = (
            ImportIssue("ambiguous_container", "candidates.0.inventory", "Контейнер другого персонажа.", True),
            ambiguity,
            ambiguity,
            ImportIssue(
                "unrecognized_text", "candidates.1.unrecognized_blocks", "Часть исходного текста требует проверки."
            ),
        )

        preview = DossierImportService._preview(draft_for(snapshot, issues=issues, selected=1))

        self.assertTrue(preview.can_submit)
        self.assertEqual(
            [("ambiguous_container", "inventory"), ("unrecognized_text", "unrecognized_blocks")],
            [(issue.code, issue.path) for issue in preview.issues],
        )
        self.assertFalse(any(issue.blocking for issue in preview.issues))

    def test_unrecognized_text_warning_tracks_the_edited_snapshot(self):
        source_warning = ImportIssue(
            "unrecognized_text", "candidates.0.unrecognized_blocks", "Часть исходного текста требует проверки."
        )
        corrected = DossierSnapshot.from_dict(
            {"profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"}}
        )
        draft = draft_for(corrected, issues=(source_warning,))

        preview = DossierImportService._preview(draft)

        self.assertEqual((), preview.issues)

    def test_legacy_plain_source_diagnostic_survives_while_old_semantic_issue_clears(self):
        original = DossierSnapshot.from_dict({"profile": {"name": "Тестовый персонаж"}})
        corrected = DossierSnapshot.from_dict(
            {"profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"}}
        )
        source_warning = ImportIssue("ambiguous_container", "inventory", "Выберите контейнер.", True)
        original_issues = (*validate_snapshot(original, for_approval=True), source_warning)

        preview = DossierImportService._preview(draft_for(corrected, issues=original_issues, candidates=(original,)))

        self.assertEqual((ImportIssue("ambiguous_container", "inventory", "Выберите контейнер."),), preview.issues)
        self.assertTrue(preview.can_submit)

    def test_new_unrecognized_blocks_are_reported_without_saved_parser_issues(self):
        snapshot = DossierSnapshot.from_dict(
            {
                "profile": {"name": "Тестовый персонаж", "village": "konoha", "rank": "genin"},
                "unrecognized_blocks": ["Непонятный раздел"],
            }
        )

        preview = DossierImportService._preview(draft_for(snapshot))

        self.assertEqual(["unrecognized_text"], [issue.code for issue in preview.issues])
        self.assertTrue(preview.can_submit)

    def test_source_inventory_warning_follows_stable_key_after_delete_or_reorder(self):
        original = keyed_snapshot()
        source_warning = ImportIssue(
            "ambiguous_item_seals", "candidates.0.inventory.1.sealed_technique", "Уточните печати."
        )
        for keys, expected in (
            (("kunai", "katana"), "inventory.0.sealed_technique"),
            (("katana", "bag", "kunai"), "inventory.2.sealed_technique"),
        ):
            with self.subTest(keys=keys):
                preview = DossierImportService._preview(
                    draft_for(keyed_snapshot(keys), issues=(source_warning,), candidates=(original,))
                )
                self.assertEqual([expected], [issue.path for issue in preview.issues])

    def test_removed_source_inventory_subject_does_not_warn_about_another_item(self):
        original = keyed_snapshot()
        source_warning = ImportIssue(
            "ambiguous_item_seals", "candidates.0.inventory.1.sealed_technique", "Уточните печати."
        )
        draft = draft_for(keyed_snapshot(("bag", "katana")), issues=(source_warning,), candidates=(original,))
        saved_payload = deepcopy(draft["payload"])

        preview = DossierImportService._preview(draft)

        self.assertEqual((), preview.issues)
        self.assertEqual(saved_payload, draft["payload"])

    def test_source_feature_warning_follows_key_instead_of_original_index(self):
        original = keyed_snapshot((), ("first", "subject", "last"))
        source_warning = ImportIssue("ambiguous_feature", "candidates.0.features.1.description", "Уточните описание.")

        preview = DossierImportService._preview(
            draft_for(keyed_snapshot((), ("subject", "last")), issues=(source_warning,), candidates=(original,))
        )

        self.assertEqual(["features.0.description"], [issue.path for issue in preview.issues])

    def test_indexed_legacy_or_missing_source_identity_stays_source_scoped(self):
        for path in ("inventory.1.sealed_technique", "candidates.0.inventory.1.sealed_technique"):
            with self.subTest(path=path):
                source_warning = ImportIssue("ambiguous_item_seals", path, "Уточните печати.")
                preview = DossierImportService._preview(draft_for(keyed_snapshot(), issues=(source_warning,)))
                self.assertEqual(["source.inventory.1.sealed_technique"], [issue.path for issue in preview.issues])

    def test_unkeyed_source_feature_diagnostic_does_not_resolve_to_current_feature(self):
        original = DossierSnapshot.from_dict(
            {"profile": {"name": "Тестовый персонаж"}, "features": [{"name": "Первый"}, {"name": "Второй"}]}
        )
        source_warning = ImportIssue("ambiguous_feature", "candidates.0.features.1.description", "Уточните описание.")

        preview = DossierImportService._preview(
            draft_for(keyed_snapshot((), ("new",)), issues=(source_warning,), candidates=(original,))
        )

        self.assertEqual(["source.features.1.description"], [issue.path for issue in preview.issues])


if __name__ == "__main__":
    unittest.main()
