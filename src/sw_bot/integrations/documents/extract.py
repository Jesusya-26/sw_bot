"""Bounded text extraction for supported dossier uploads."""

from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from sw_bot.messages import text as copy_text

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARACTERS = 2_000_000
MAX_PDF_PAGES = 100
MAX_DOCX_EXPANDED_BYTES = 40 * 1024 * 1024
MAX_DOCX_TABLE_WIDTH = 1024
MAX_DOCX_TABLE_CELLS = 100_000


class DocumentExtractionError(ValueError):
    """An unsupported or unreadable user document."""


def extract_text(content: bytes, filename: str, *, strip_page_numbers: bool = False) -> str:
    """Extract bounded text from a supported upload and translate invalid documents into a safe import error."""
    if not isinstance(content, bytes) or not content or len(content) > MAX_UPLOAD_BYTES:
        raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_01"))
    extension = PurePosixPath(filename.replace("\\", "/")).suffix.casefold()
    try:
        if extension == ".txt":
            text = content.decode("utf-8-sig")
            if "\x00" in text:
                raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_02"))
        elif extension == ".docx":
            text = _extract_docx(content)
        elif extension == ".pdf":
            text = _extract_pdf(content, strip_page_numbers=strip_page_numbers)
        else:
            raise DocumentExtractionError(copy_text("imports._upload_source.text_02"))
    except DocumentExtractionError:
        raise
    except ImportError as exc:
        raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_04")) from exc
    except (ValueError, OSError, KeyError, BadZipFile, UnicodeError) as exc:
        raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_05")) from exc
    if not text.strip():
        raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_06"))
    if len(text) > MAX_TEXT_CHARACTERS:
        raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_07"))
    return text.strip()


def _extract_docx(content: bytes) -> str:
    # Check the ZIP envelope before the parser expands it.
    """Read paragraphs and tables in document order after validating the ZIP and expansion limits."""
    with ZipFile(BytesIO(content)) as archive:
        if (
            len(archive.infolist()) > 2_000
            or sum(item.file_size for item in archive.infolist()) > MAX_DOCX_EXPANDED_BYTES
        ):
            raise DocumentExtractionError(copy_text("documents.extract._extract_docx.text_01"))
        if any(item.flag_bits & 1 for item in archive.infolist()):
            raise DocumentExtractionError(copy_text("documents.extract._extract_docx.text_02"))
    from docx import Document  # pylint: disable=import-outside-toplevel
    from docx.oxml.exceptions import InvalidXmlError  # pylint: disable=import-outside-toplevel
    from docx.table import Table  # pylint: disable=import-outside-toplevel
    from lxml.etree import XMLSyntaxError  # pylint: disable=import-outside-toplevel,no-name-in-module

    try:
        document = Document(BytesIO(content))
        parts = []
        size = 0
        cells_left = MAX_DOCX_TABLE_CELLS
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                text, used_cells = _extract_table(block, MAX_TEXT_CHARACTERS - size, cells_left)
                cells_left -= used_cells
            else:
                text = block.text
            parts.append(text)
            size += len(text)
            if size > MAX_TEXT_CHARACTERS:
                raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_07"))
        return "\n".join(parts)
    except (XMLSyntaxError, InvalidXmlError) as exc:
        raise DocumentExtractionError(copy_text("documents.extract._extract_docx.text_04")) from exc


def _extract_table(table, text_budget: int, cell_budget: int) -> tuple[str, int]:
    """Resolve merged physical cells iteratively, bounding expansion before allocation."""
    from docx.oxml.ns import qn  # pylint: disable=import-outside-toplevel

    lines, previous = [], {}
    used_cells = 0
    for row in table._tbl.iterchildren(qn("w:tr")):  # pylint: disable=protected-access
        offset = row.grid_before
        if not 0 <= offset <= MAX_DOCX_TABLE_WIDTH or not 0 <= row.grid_after <= MAX_DOCX_TABLE_WIDTH:
            raise DocumentExtractionError(copy_text("documents.extract._extract_table.text_01"))
        # Empty rows consume a slot too, so empty-table input cannot evade the work budget.
        used_cells += 1
        if used_cells > cell_budget:
            raise DocumentExtractionError(copy_text("documents.extract._extract_table.text_02"))
        current, texts = {}, []
        for cell in row.iterchildren(qn("w:tc")):
            span = cell.grid_span
            if not 1 <= span <= MAX_DOCX_TABLE_WIDTH or offset + span + row.grid_after > MAX_DOCX_TABLE_WIDTH:
                raise DocumentExtractionError(copy_text("documents.extract._extract_table.text_03"))
            used_cells += span
            if used_cells > cell_budget:
                raise DocumentExtractionError(copy_text("documents.extract._extract_table.text_02"))
            key = offset, span
            text = _table_cell_text(table, cell, previous, key)
            text_budget -= (len(text) + 1) * span
            if text_budget < 0:
                raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_07"))
            texts.extend([text] * span)
            current[key] = text
            offset += span
        lines.append("\t".join(texts))
        previous = current
    return "\n".join(lines), used_cells


def _table_cell_text(table, cell, previous, key):
    """Use the preceding row for vertical merges and reject orphan continuations."""
    from docx.table import _Cell  # pylint: disable=import-outside-toplevel

    if cell.vMerge != "continue":
        return _Cell(cell, table).text
    if key not in previous:
        raise DocumentExtractionError(copy_text("documents.extract._extract_table.text_05"))
    return previous[key]


def _extract_pdf(content: bytes, *, strip_page_numbers: bool = False) -> str:
    """Extract text page by page from a non-encrypted PDF while enforcing page and character limits."""
    from pypdf import PdfReader  # pylint: disable=import-outside-toplevel
    from pypdf.errors import PyPdfError  # pylint: disable=import-outside-toplevel

    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise DocumentExtractionError(copy_text("documents.extract._extract_pdf.text_01"))
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentExtractionError(copy_text("documents.extract._extract_pdf.text_02"))
        parts = []
        size = 0
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ""
            remaining = MAX_TEXT_CHARACTERS - size
            if len(text) > remaining:
                raise DocumentExtractionError(copy_text("documents.extract.extract_text.text_07"))
            # Some PDFs emit each word on its own line, including list markers.
            bare_bullets = sum(line.strip() == "•" for line in text.splitlines())
            if bare_bullets:
                try:
                    positioned = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
                except (PyPdfError, ValueError):
                    positioned = ""
                if (
                    0 < len(positioned) <= remaining
                    and sum(line.strip() == "•" for line in positioned.splitlines()) < bare_bullets
                    and "".join(positioned.split()) == "".join(text.split())
                ):
                    text = positioned
            size += len(text)
            if strip_page_numbers:
                first, separator, body = text.lstrip().partition("\n")
                if separator and first.strip() == str(number):
                    text = body
            parts.append(text)
        return "\n".join(parts)
    except PyPdfError as exc:
        raise DocumentExtractionError(copy_text("documents.extract._extract_pdf.text_04")) from exc
