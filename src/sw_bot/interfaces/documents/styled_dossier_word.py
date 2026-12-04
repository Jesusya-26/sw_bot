"""Render the dossier design as native, editable Word content."""

import re
from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from PIL import Image, ImageOps

from sw_bot.interfaces.documents.styled_dossier import SPACING, TYPE_SIZES, visible_blocks


def _xml_text(text):
    """Keep authored text literal while dropping characters XML cannot store."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(text))


def _styled_pages(document, design):
    """Set A4 margins and write the document's page color and frame."""
    background = OxmlElement("w:background")
    background.set(qn("w:color"), design.paper[1:].upper())
    document.element.insert(0, background)
    document.settings.element.insert_element_before(
        OxmlElement("w:displayBackgroundShape"),
        "w:printPostScriptOverText",
        "w:embedTrueTypeFonts",
        "w:proofState",
        "w:defaultTabStop",
    )

    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Pt(46)
    section.top_margin, section.bottom_margin = Pt(59), Pt(50)
    if design.frame == "off":
        return
    borders = OxmlElement("w:pgBorders")
    borders.set(qn("w:offsetFrom"), "page")
    for edge in ("top", "left", "bottom", "right"):
        border = OxmlElement(f"w:{edge}")
        border.set(qn("w:val"), "double" if design.frame == "double" else "single")
        border.set(qn("w:color"), design.accent[1:].upper())
        border.set(qn("w:sz"), "8")
        border.set(qn("w:space"), "21")
        borders.append(border)
    document.element.body.sectPr.insert_element_before(borders, "w:lnNumType", "w:pgNumType", "w:cols", "w:docGrid")


def _styled_paragraphs(document, design):
    """Translate the selected typography and spacing into Word paragraph styles."""
    title_size, heading_size, body_size = TYPE_SIZES[design.typeface]
    density = SPACING[design.spacing]
    typeface = "Georgia" if design.typeface == "serif" else "Arial"
    for name, size, color, bold in (
        ("Normal", body_size, design.ink, False),
        ("Title", title_size, design.ink, True),
        ("Heading 1", heading_size, design.ink, True),
        ("Subtitle", body_size, design.accent, True),
        ("Quote", body_size, design.ink, False),
    ):
        _apply_paragraph_style(document.styles[name], typeface, density, (size, color, bold))
    heading = document.styles["Heading 1"]
    heading.paragraph_format.space_before = Pt(17 * density)
    heading.paragraph_format.keep_with_next = True
    for border in document.styles["Title"].element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")


def _apply_paragraph_style(style, typeface, density, typography):
    """Set explicit fonts and spacing so Word theme defaults cannot change the design."""
    size, color, bold = typography
    style.font.name = typeface
    fonts = style.element.rPr.rFonts
    for attribute in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
        fonts.attrib.pop(qn(f"w:{attribute}"), None)
    style.font.size = Pt(size)
    style.font.color.rgb = RGBColor.from_string(color[1:].upper())
    style.font.bold = bold
    style.paragraph_format.space_after = Pt(4 * density)
    style.paragraph_format.line_spacing = Pt(max(15 * density, size * 1.18))


def _cover_art(design, images):
    """Composite the gallery layers using the same crop and proportions as the PDF."""
    background = images.get(design.background)
    portrait = images.get(design.portrait)
    emblem = images.get(design.emblem)
    if not (background or portrait or emblem):
        return None
    height = 600 if background or portrait else 128
    art = Image.new("RGBA", (1004, height), design.paper)
    for content, size, position, crop in (
        (background, (1004, 600), (0, 0), (0.5, 0.5)),
        (portrait, (1004, 548), (0, 28), (design.crop_x / 100, design.crop_y / 100)),
        (emblem, (96, 96), (900, 30), (0.5, 0.5)),
    ):
        if content:
            with Image.open(BytesIO(content)) as source:
                layer = ImageOps.fit(source.convert("RGBA"), size, Image.Resampling.LANCZOS, centering=crop)
                art.alpha_composite(layer, position)
    output = BytesIO()
    art.convert("RGB").save(output, "JPEG", quality=89)
    return output


def _insert_picture(document, picture, width):
    """Let the line grow to the image height instead of clipping it to body leading."""
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.line_spacing = 1.0
    paragraph.add_run().add_picture(picture, width=Pt(width))


def render_styled_word_dossier(design, name, sections, facts, images) -> bytes:
    """Write a designed cover and ordered blocks, with text editable in Word."""
    document = Document()
    document.core_properties.title = _xml_text(design.title or name)
    document.core_properties.author = "Shinobi Way"
    _styled_pages(document, design)
    _styled_paragraphs(document, design)
    if art := _cover_art(design, images):
        _insert_picture(document, art, 502)
    document.add_paragraph("SHINOBI WAY / ДОСЬЕ", "Subtitle")
    document.add_paragraph(_xml_text(design.title or name), "Title")
    if design.title and design.title != name:
        document.add_paragraph(_xml_text(name))
    if design.subtitle:
        document.add_paragraph(_xml_text(design.subtitle), "Subtitle")
    if design.quote:
        document.add_paragraph(f"«{_xml_text(design.quote)}»", "Quote")
    for field in design.cover_fields:
        if facts.get(field):
            document.add_paragraph(_xml_text(facts[field]))

    blocks = list(visible_blocks(design, sections))
    if blocks:
        document.add_page_break()
    for block, title, lines in blocks:
        entry = title or ("Иллюстрация" if block.kind == "image" else "Заметка")
        document.add_paragraph(_xml_text(entry), "Heading 1")
        if block.kind == "image":
            if content := images.get(block.image):
                picture = BytesIO(content)
                with Image.open(picture) as source:
                    width = min(474, 300 * source.width / source.height)
                _insert_picture(document, picture, width)
            else:
                document.add_paragraph("Изображение недоступно", "Subtitle")
        for line in lines:
            document.add_paragraph(_xml_text(line))
    output = BytesIO()
    document.save(output)
    return output.getvalue()
