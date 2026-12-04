"""Private attachment previews stay separate from editable text and original downloads."""

import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import BufferedInputFile, InputMediaPhoto
from PIL import Image

from sw_bot.interfaces.telegram.media import send_attachment, show_images


def image_bytes(color="red", size=(8, 6), *, mode="RGB", image_format="PNG", exif=None):
    output = BytesIO()
    image = Image.new(mode, size, color)
    image.save(output, format=image_format, **({"exif": exif} if exif else {}))
    return output.getvalue()


def download(content, *, attachment_id=1, file_name="Фото.png", is_image=True, media_type="image/png"):
    return SimpleNamespace(
        attachment=SimpleNamespace(
            attachment_id=attachment_id,
            target_kind="character",
            target_id=7,
            file_name=file_name,
            media_type=media_type,
            byte_size=len(content),
            is_image=is_image,
            is_main=False,
            created_at=None,
        ),
        content=content,
    )


def message():
    return SimpleNamespace(answer_photo=AsyncMock(), answer_media_group=AsyncMock(), answer_document=AsyncMock())


class MediaDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_image_list_sends_nothing(self):
        target = message()
        self.assertFalse(await show_images(target, []))
        target.answer_photo.assert_not_awaited()
        target.answer_media_group.assert_not_awaited()
        target.answer_document.assert_not_awaited()

    async def test_single_image_is_a_private_byte_upload_without_a_text_caption(self):
        target = message()
        self.assertTrue(await show_images(target, [download(image_bytes())]))
        upload = target.answer_photo.call_args.kwargs["photo"]
        self.assertIsInstance(upload, BufferedInputFile)
        with Image.open(BytesIO(upload.data)) as preview:
            self.assertEqual("JPEG", preview.format)
            self.assertEqual((8, 6), preview.size)
        self.assertNotIn("caption", target.answer_photo.call_args.kwargs)
        target.answer_media_group.assert_not_awaited()
        target.answer_document.assert_not_awaited()

    async def test_three_images_form_one_album_in_attachment_order(self):
        target = message()
        images = [
            download(image_bytes(color), attachment_id=index) for index, color in enumerate(("red", "lime", "blue"), 1)
        ]
        self.assertTrue(await show_images(target, images))
        album = target.answer_media_group.call_args.kwargs["media"]
        self.assertEqual(3, len(album))
        for media, channel in zip(album, (0, 1, 2)):
            self.assertIsInstance(media, InputMediaPhoto)
            self.assertIsInstance(media.media, BufferedInputFile)
            self.assertIsNone(media.caption)
            with Image.open(BytesIO(media.media.data)) as preview:
                self.assertGreater(preview.getpixel((0, 0))[channel], 245)
        target.answer_photo.assert_not_awaited()
        target.answer_document.assert_not_awaited()

    async def test_album_is_bounded_to_three_valid_images(self):
        target = message()
        images = [download(image_bytes(), attachment_id=index) for index in range(1, 5)]
        await show_images(target, images)
        self.assertEqual(3, len(target.answer_media_group.call_args.kwargs["media"]))

    async def test_download_keeps_original_bytes_and_filename_even_for_images(self):
        target = message()
        original = image_bytes(mode="RGBA", color=(10, 20, 30, 0))
        await send_attachment(target, download(original, file_name="Герой & фон.png"))
        upload = target.answer_document.call_args.kwargs["document"]
        self.assertIsInstance(upload, BufferedInputFile)
        self.assertEqual(original, upload.data)
        self.assertEqual("Герой & фон.png", upload.filename)
        target.answer_photo.assert_not_awaited()
        target.answer_media_group.assert_not_awaited()

    async def test_preview_applies_exif_orientation_and_flattens_alpha_on_white(self):
        target = message()
        exif = Image.Exif()
        exif[274] = 6
        rotated = image_bytes(size=(12, 8), image_format="JPEG", exif=exif)
        transparent = image_bytes(mode="RGBA", color=(255, 0, 0, 0))
        await show_images(target, [download(rotated), download(transparent, attachment_id=2)])
        album = target.answer_media_group.call_args.kwargs["media"]
        with Image.open(BytesIO(album[0].media.data)) as preview:
            self.assertEqual((8, 12), preview.size)
            self.assertEqual(1, preview.getexif().get(274, 1))
        with Image.open(BytesIO(album[1].media.data)) as preview:
            self.assertEqual("RGB", preview.mode)
            self.assertTrue(all(channel >= 248 for channel in preview.getpixel((0, 0))))

    async def test_preview_bounds_resolution_and_extreme_aspect_ratio(self):
        target = message()
        await show_images(target, [download(image_bytes(size=(4000, 10)))])
        with Image.open(BytesIO(target.answer_photo.call_args.kwargs["photo"].data)) as preview:
            self.assertLessEqual(max(preview.size), 2560)
            self.assertLessEqual(max(preview.size) / min(preview.size), 20)

    async def test_gif_and_webp_are_previewed_as_static_jpeg(self):
        target = message()
        animated = BytesIO()
        Image.new("RGB", (8, 6), "red").save(
            animated, format="GIF", save_all=True, append_images=[Image.new("RGB", (8, 6), "blue")]
        )
        await show_images(
            target,
            [
                download(animated.getvalue(), media_type="image/gif"),
                download(image_bytes(image_format="WEBP"), attachment_id=2, media_type="image/webp"),
            ],
        )
        for media in target.answer_media_group.call_args.kwargs["media"]:
            with Image.open(BytesIO(media.media.data)) as preview:
                self.assertEqual("JPEG", preview.format)
        with Image.open(BytesIO(target.answer_media_group.call_args.kwargs["media"][0].media.data)) as preview:
            self.assertGreater(preview.getpixel((0, 0))[0], 245)

    async def test_image_exceeding_pixel_limit_does_not_get_decoded_for_preview(self):
        target = message()
        self.assertFalse(await show_images(target, [download(image_bytes(color=0, size=(5001, 4000), mode="P"))]))
        target.answer_photo.assert_not_awaited()
        target.answer_media_group.assert_not_awaited()

    async def test_invalid_or_non_image_uploads_do_not_break_the_text_card(self):
        target = message()
        self.assertFalse(
            await show_images(
                target,
                [
                    download(b"invalid image"),
                    download(b"<svg></svg>", media_type="image/svg+xml"),
                    download(b"data", is_image=False),
                ],
            )
        )
        target.answer_photo.assert_not_awaited()
        target.answer_media_group.assert_not_awaited()
        target.answer_document.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
