"""Lay out a subscriber's cover and dossier blocks as a printable PDF."""

# ReportLab is optional. Keep its imports local, and keep the layout coordinates and styles visible together.
# pylint: disable=import-outside-toplevel,too-many-locals

from html import escape
from io import BytesIO

from PIL import Image, ImageOps

from sw_bot.interfaces.documents.dossier import FONT_DIRECTORY

TYPE_SIZES = {
    "editorial": (39, 19, 10),
    "serif": (39, 19, 10),
    "bold": (46, 22, 11),
    "compact": (32, 16, 9),
}
SPACING = {"compact": 0.86, "normal": 1.0, "wide": 1.2}


def prepare_image(content: bytes) -> bytes:
    """Produce bounded, upright images, preserving transparent emblems."""
    with Image.open(BytesIO(content)) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((2160, 2160))
        image = image.convert("RGBA")
        output = BytesIO()
        if image.getchannel("A").getextrema()[0] < 255:
            image.save(output, format="PNG")
        else:
            image.convert("RGB").save(output, format="JPEG", quality=88)
        return output.getvalue()


def visible_blocks(design, sections):
    """Resolve headings and rows once for both the contents and the print pages."""
    for block in design.blocks:
        if not block.visible:
            continue
        if block.kind == "section":
            section = sections[block.section]
            yield block, block.title or section.get("title", block.section), section["lines"]
        else:
            yield block, block.title, block.body.splitlines()


def _styles(design):
    """Apply the selected Cyrillic typography and design colors."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    faces = (("ShinobiGolos", "GolosText-Regular.ttf"), ("ShinobiManrope", "Manrope-ExtraBold.ttf"))
    if design.typeface == "serif":
        faces = (("ShinobiSerif", "NotoSerif-Regular.ttf"), ("ShinobiSerifBold", "NotoSerif-Bold.ttf"))
    for font, file in faces:
        if font not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(font, str(FONT_DIRECTORY / file)))
    regular_font, heading_font = (font for font, _ in faces)
    density = SPACING[design.spacing]
    title_size, heading_size, body_size = TYPE_SIZES[design.typeface]
    ink, accent = HexColor(design.ink), HexColor(design.accent)
    body = ParagraphStyle(
        "StyledDossierBody",
        fontName=regular_font,
        fontSize=body_size,
        leading=15 * density,
        textColor=ink,
        spaceAfter=4 * density,
        splitLongWords=True,
    )
    heading = ParagraphStyle(
        "StyledDossierHeading",
        parent=body,
        fontName=heading_font,
        fontSize=heading_size,
        leading=heading_size * 1.3,
        spaceBefore=17 * density,
        spaceAfter=7,
        keepWithNext=True,
    )
    title = ParagraphStyle(
        "StyledDossierTitle",
        parent=heading,
        fontSize=title_size,
        leading=title_size * 1.14,
        spaceBefore=9,
    )
    label = ParagraphStyle("StyledDossierLabel", parent=body, textColor=accent, fontName=heading_font)
    return body, heading, title, label


def _plain(value):
    """Escape player-authored text before handing it to ReportLab."""
    return escape(str(value)).replace("\n", "<br/>")


def _photo(content, width, height, *, crop=None):
    """Fit an image to the requested frame, with optional position-aware cropping."""
    from reportlab.lib.utils import ImageReader

    with Image.open(BytesIO(content)) as image:
        if crop is not None:
            density = min(3, image.width / width, image.height / height)
            image = ImageOps.fit(
                image,
                (max(1, round(width * density)), max(1, round(height * density))),
                Image.Resampling.LANCZOS,
                centering=crop,
            )
        return ImageReader(image.copy())


def _cover(design, name, facts, images, styles):
    """Write the cover over a separately painted portrait and background."""
    from reportlab.platypus import Paragraph, Spacer

    body, _, title, label = styles
    portrait = bool(images.get(design.portrait) or images.get(design.background))
    story = [Spacer(1, 306 if portrait else 116), Paragraph("SHINOBI WAY &nbsp; / &nbsp; ДОСЬЕ", label)]
    story.append(Paragraph(_plain(design.title or name), title))
    if design.title and design.title != name:
        story.append(Paragraph(_plain(name), body))
    if design.subtitle:
        story.append(Paragraph(_plain(design.subtitle), label))
    if design.quote:
        story.extend((Spacer(1, 13), Paragraph("«" + _plain(design.quote) + "»", body)))
    story.append(Spacer(1, 13))
    for field in design.cover_fields:
        if facts.get(field):
            story.append(Paragraph(_plain(facts[field]), body))
    return story


def _pages(design, name, images, body_font):
    """Create the shared paper, cover artwork, frame, and running page numbers."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4

    width, height = A4
    paper, ink, accent = (HexColor(value) for value in (design.paper, design.ink, design.accent))

    def paint(canvas, doc):
        """Draw the dossier paper and page ornaments behind the printable contents."""
        canvas.saveState()
        canvas.setFillColor(paper)
        canvas.rect(0, 0, width, height, fill=1, stroke=0)
        canvas.setStrokeColor(accent)
        if design.frame != "off":
            for inset in ((21, 25) if design.frame == "double" else (21,)):
                canvas.rect(inset, inset, width - 2 * inset, height - 2 * inset, fill=0)
        if doc.page == 1:
            if background := images.get(design.background):
                canvas.drawImage(
                    _photo(background, 502, 300, crop=(0.5, 0.5)), 46, 483, width=502, height=300, mask="auto"
                )
            if portrait := images.get(design.portrait):
                crop = (design.crop_x / 100, design.crop_y / 100)
                canvas.drawImage(_photo(portrait, 502, 274, crop=crop), 46, 495, width=502, height=274, mask="auto")
            if emblem := images.get(design.emblem):
                canvas.drawImage(
                    _photo(emblem, 48, 48, crop=(0.5, 0.5)),
                    width - 104,
                    720,
                    width=48,
                    height=48,
                    mask="auto",
                )
        else:
            canvas.setFont(body_font, 8)
            canvas.setFillColor(ink)
            canvas.drawString(46, height - 36, name[:85])
            canvas.drawRightString(width - 46, 33, str(doc.page))
            canvas.line(46, height - 42, width - 46, height - 42)
        canvas.restoreState()

    return paint


def render_styled_dossier(design, name, sections, facts, images) -> bytes:
    """Render the cover, linked contents and selected blocks with automatic page breaks."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Image as PDFImage
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    styles = _styles(design)
    body, heading, _, label = styles
    story = _cover(design, name, facts, images, styles)
    blocks = list(visible_blocks(design, sections))
    if blocks:
        story.extend((PageBreak(), Paragraph("Оглавление", heading)))
        for index, (block, title, _) in enumerate(blocks):
            entry = title or ("Иллюстрация" if block.kind == "image" else "Заметка")
            story.append(Paragraph(f'<link href="#block-{index}">{_plain(entry)}</link>', body))
        story.append(PageBreak())
    for index, (block, title, lines) in enumerate(blocks):
        entry = title or ("Иллюстрация" if block.kind == "image" else "Заметка")
        story.append(Paragraph(f'<a name="block-{index}"/>{_plain(entry)}', heading))
        if block.kind == "image":
            if content := images.get(block.image):
                picture = PDFImage(BytesIO(content), width=474, height=300, kind="proportional")
                picture.hAlign = "LEFT"
                story.append(picture)
            else:
                story.append(Paragraph("Изображение недоступно", label))
        for line in lines:
            if line.strip():
                story.append(Paragraph(_plain(line), body))
            else:
                story.append(Spacer(1, 4))
    result = BytesIO()
    document = SimpleDocTemplate(
        result,
        pagesize=A4,
        leftMargin=46,
        rightMargin=46,
        topMargin=59,
        bottomMargin=50,
        title=design.title or name,
        author="Shinobi Way",
    )
    paint = _pages(design, name, images, body.fontName)
    document.build(story, onFirstPage=paint, onLaterPages=paint)
    return result.getvalue()
