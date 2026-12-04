"""Produce complete UTF-8, Word and PDF dossiers with consistent section presentation."""

# Optional rendering libraries are imported only for the selected output format.
# pylint: disable=import-outside-toplevel,redefined-builtin,too-few-public-methods

import re
from html import escape
from io import BytesIO
from pathlib import Path

from sw_bot.modules.characters.queries import DossierView

FONT_DIRECTORY = Path(__file__).with_name("fonts")


class DossierExportRenderer:
    """Render accepted data; optional document libraries load only when requested."""

    version = "dossier-files-v9"

    def render(self, dossier: DossierView, format: str) -> bytes:
        """Reuse the compact dossier presentation without interpreting user markup."""
        # The presentation stays in an interface adapter, outside application services.
        from sw_bot.interfaces.telegram.display_names import normalize_name
        from sw_bot.interfaces.telegram.dossier_view import DOSSIER_CATEGORIES, render_dossier_category

        title = f"Досье {normalize_name(dossier.name)}"
        sections = [render_dossier_category(category, dossier.sections) for category in DOSSIER_CATEGORIES]
        if format == "txt":
            return (title + "\n\n" + "\n\n".join(map(str, sections)) + "\n").encode("utf-8")
        if format == "docx":
            return _docx(title, sections)
        if format == "pdf":
            return _pdf(title, sections)
        raise ValueError("Unsupported dossier format")


def render_document(title, sections, format):
    """Render shared text sections using the established export typography."""
    if format == "pdf":
        return _pdf(title, sections)
    if format == "docx":
        return _docx(title, sections)
    if format == "txt":
        return (title + "\n\n" + "\n\n".join(map(str, sections)) + "\n").encode("utf-8")
    raise ValueError("Unsupported document format")


def _lines(section):
    """Retain source emphasis while deriving restrained labels for ordinary sections."""
    offset = 0
    for line in str(section).splitlines():
        explicit = [
            (max(start, offset) - offset, min(end, offset + len(line)) - offset)
            for start, end in getattr(section, "bold_spans", ())
            if start < offset + len(line) and end > offset
        ]
        literal = any(
            start < offset + len(line) and end > offset for start, end in getattr(section, "literal_spans", ())
        )
        if not explicit and not literal:
            bullet = re.match(r"\s*•\s+(.+?)(?: ×| —|$)", line)
            label = re.match(r"\s*([^:\n]{1,64}:)(?:\s|$)", line)
            if bullet:
                explicit = [(bullet.start(1), bullet.end(1))]
            elif label:
                explicit = [(label.start(1), label.end(1))]
        yield line, explicit
        offset += len(line) + 1


def _runs(line, spans):
    """Split formatted dossier text into printable runs and their emphasis flags."""
    position = 0
    for start, end in sorted(spans):
        if start > position:
            yield line[position:start], False
        yield line[start:end], True
        position = max(position, end)
    if position < len(line):
        yield line[position:], False


def _docx(title, sections):
    """Render the dossier as a Word document from shared display sections."""
    from docx import Document

    document = Document()
    _configure_word(document)
    document.add_paragraph(title, "Title")
    for section in sections:
        lines = list(_lines(section))
        document.add_paragraph(lines[0][0], "Heading 1")
        for line, spans in lines[1:]:
            paragraph = document.add_paragraph()
            if line.lstrip().startswith("• ") and " ×" not in line:
                paragraph.paragraph_format.keep_with_next = True
            for text, bold in _runs(line, spans):
                paragraph.add_run(text).bold = bold
    result = BytesIO()
    document.save(result)
    return result.getvalue()


def _configure_word(document):
    """Set the Word document defaults used by the dossier layout."""
    from docx.shared import Cm, Pt, RGBColor

    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(3)
    for heading in ("Title", "Heading 1"):
        document.styles[heading].font.color.rgb = RGBColor(0, 0, 0)
    for section in document.sections:
        section.top_margin = section.bottom_margin = Cm(1.7)
        section.left_margin = section.right_margin = Cm(1.8)


def _pdf_styles():
    """Build the ReportLab paragraph styles for headings and body text."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "ShinobiNoto" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("ShinobiNoto", str(FONT_DIRECTORY / "NotoSans-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("ShinobiNotoBold", str(FONT_DIRECTORY / "NotoSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("ShinobiNoto", normal="ShinobiNoto", bold="ShinobiNotoBold")
    body = ParagraphStyle(
        "DossierBody", fontName="ShinobiNoto", fontSize=9, leading=13, textColor=colors.HexColor("#20242a")
    )
    heading = ParagraphStyle(
        "DossierSection",
        parent=body,
        fontName="ShinobiNotoBold",
        fontSize=13,
        leading=18,
        spaceBefore=14,
        spaceAfter=7,
        keepWithNext=True,
    )
    title_style = ParagraphStyle("DossierTitle", parent=heading, fontSize=20, leading=26, spaceBefore=0)
    return body, heading, title_style


def _pdf_paragraphs(block, body):
    """Convert one formatted section to ReportLab paragraphs."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Spacer

    paragraphs = []
    for line, spans in _lines(block):
        if not line.strip():
            paragraphs.append(Spacer(1, 5))
            continue
        text = "".join(f"<b>{escape(text)}</b>" if bold else escape(text) for text, bold in _runs(line, spans))
        indent = len(line) - len(line.lstrip())
        keep = line.lstrip().startswith("• ") and " ×" not in line
        style = ParagraphStyle("DossierLine", parent=body, leftIndent=min(indent * 3, 60), keepWithNext=keep)
        paragraphs.append(Paragraph(text, style))
    return paragraphs


def _pdf_story(title, sections, styles):
    """Build the ordered dossier contents for the PDF document."""
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, Spacer

    body, heading, title_style = styles
    story = [Paragraph(escape(title), title_style), Spacer(1, 3 * mm)]
    for section in sections:
        first, _, _body = section.partition("\n\n")
        story.append(Paragraph(escape(first), heading))
        if hasattr(section, "blocks"):
            for block in section.blocks:
                story.append(KeepTogether(_pdf_paragraphs(block, body)))
                story.append(Spacer(1, 6))
        else:
            story.extend(_pdf_paragraphs(section[len(first) + 2 :], body))
    return story


def _pdf(title, sections):
    """Render the dossier to PDF bytes, including page footers."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate

    story = _pdf_story(title, sections, _pdf_styles())
    result = BytesIO()
    document = SimpleDocTemplate(
        result,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=17 * mm,
        title=title,
        author="Shinobi Way",
    )

    def footer(canvas, _document):
        """Draw the page footer inside the reserved page margin."""
        canvas.saveState()
        canvas.setFont("ShinobiNoto", 8)
        canvas.setFillColorRGB(0.4, 0.44, 0.5)
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, str(canvas.getPageNumber()))
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return result.getvalue()
