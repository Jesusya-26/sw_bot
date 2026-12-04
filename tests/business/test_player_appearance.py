"""Verify publication and ownership of cabinet appearance projections."""

from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from sw_bot.interfaces.http.dossier_editor_schema import Design
from sw_bot.interfaces.http.player_appearance import cabinet_appearance


class PlayerAppearanceTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.editor = AsyncMock()
        self.current = AsyncMock(return_value=SimpleNamespace(character_id=15))
        self.gallery = AsyncMock(return_value=SimpleNamespace(items=(), next_cursor=None))
        self.services = SimpleNamespace(
            shinobipass=SimpleNamespace(appearance=SimpleNamespace(editor=self.editor)),
            character_queries=SimpleNamespace(get_current=self.current),
            attachments=SimpleNamespace(list_for_target=self.gallery),
        )

    async def test_missing_or_invalid_settings_use_the_plain_card(self):
        self.editor.return_value = {}
        self.assertIsNone(await cabinet_appearance(self.services, 51, 15))
        self.editor.return_value = {"designs": [{"paper": "not-a-color"}]}
        self.assertIsNone(await cabinet_appearance(self.services, 51, 15))
        self.gallery.assert_not_awaited()

    async def test_legacy_saved_appearance_is_displayed_without_a_new_variant(self):
        self.editor.return_value = {"theme": "scroll", "title": "Архив", "tagline": "", "designs": []}
        design = await cabinet_appearance(self.services, 51, 15)
        self.assertEqual((design["preset"], design["title"]), ("scroll", "Архив"))

    async def test_standard_layout_bypasses_saved_designs_and_gallery_reads(self):
        self.editor.return_value = {
            "theme": "scroll",
            "designs": [Design(title="Сохранённый вариант", portrait="16").model_dump(mode="json")],
            "use_default": True,
        }
        self.assertIsNone(await cabinet_appearance(self.services, 51, 15))
        self.gallery.assert_not_awaited()

    async def test_an_arbitrary_character_never_uses_wider_staff_access(self):
        self.assertIsNone(await cabinet_appearance(self.services, 51, 16))
        self.editor.assert_not_awaited()

    async def test_first_saved_variant_uses_only_images_from_its_own_gallery(self):
        first = Design.model_validate(
            {
                "name": "Кабинет",
                "paper": "#ff0000",
                "portrait": "16",
                "background": "17",
                "emblem": "18",
                "blocks": [{"kind": "image", "image": "19"}, {"kind": "section", "section": "overview"}],
            }
        ).model_dump(mode="json")
        self.editor.return_value = {"designs": [first, Design(name="Другой вариант").model_dump(mode="json")]}
        self.gallery.side_effect = [
            SimpleNamespace(items=(image(16, 15), image(17, 99)), next_cursor=8),
            SimpleNamespace(items=(image(19, 15),), next_cursor=None),
        ]
        result = await cabinet_appearance(self.services, 51, 15)
        self.assertEqual((result["name"], result["paper"]), ("Кабинет", "#ff0000"))
        self.assertEqual((result["portrait"], result["background"], result["emblem"]), ("16", None, None))
        self.assertEqual(result["blocks"][0]["image"], "19")
        self.assertEqual(result["blocks"][1]["section"], "overview")
        self.assertEqual(first["background"], "17")
        self.assertEqual([call.kwargs["cursor"] for call in self.gallery.await_args_list], [0, 8])


def image(attachment_id, character_id):
    return SimpleNamespace(attachment_id=attachment_id, target_kind="character", target_id=character_id, is_image=True)
