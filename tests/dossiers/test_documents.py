import unittest
from io import BytesIO
from zipfile import ZipFile

from sw_bot.integrations.documents.extract import DocumentExtractionError, extract_text


class DocumentExtractionTests(unittest.TestCase):
    def docx_table(self, spans, *, text="x"):
        from docx import Document
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn

        document = Document()
        table = document.add_table(rows=1, cols=len(spans))
        for cell, span in zip(table.rows[0].cells, spans):
            cell.text = text
            value = OxmlElement("w:gridSpan")
            value.set(qn("w:val"), str(span))
            cell._tc.get_or_add_tcPr().append(value)
        buffer = BytesIO()
        document.save(buffer)
        return buffer.getvalue()

    def test_docx_rejects_invalid_or_amplifying_table_spans(self):
        for spans in ([4096], [0], [-1], [4097, -4096]):
            with self.subTest(spans=spans), self.assertRaises(DocumentExtractionError):
                extract_text(self.docx_table(spans), "bad.docx")

    def test_docx_merged_cells_preserve_text_without_recursive_expansion(self):
        from docx import Document

        document = Document()
        table = document.add_table(rows=20, cols=1)
        table.cell(0, 0).merge(table.cell(19, 0)).text = "Merged"
        buffer = BytesIO()
        document.save(buffer)
        self.assertEqual(extract_text(buffer.getvalue(), "merged.docx"), "\n".join(["Merged"] * 20))

    def test_docx_horizontal_merge_preserves_uniform_row_text(self):
        self.assertEqual(extract_text(self.docx_table([2], text="Merged"), "merged.docx"), "Merged\tMerged")

    def test_docx_rejects_orphaned_vertical_merge(self):
        from docx import Document
        from docx.oxml import OxmlElement

        document = Document()
        cell = document.add_table(rows=1, cols=1).cell(0, 0)
        cell.text = "x"
        cell._tc.get_or_add_tcPr().append(OxmlElement("w:vMerge"))
        buffer = BytesIO()
        document.save(buffer)
        with self.assertRaises(DocumentExtractionError):
            extract_text(buffer.getvalue(), "bad.docx")

    def test_docx_invalid_table_attributes_raise_a_document_error(self):
        from docx import Document
        from docx.oxml import OxmlElement

        for name in ("gridBefore", "gridAfter", "gridSpan"):
            document = Document()
            table = document.add_table(rows=1, cols=1)
            table.cell(0, 0).text = "x"
            if name == "gridSpan":
                parent = table.cell(0, 0)._tc.get_or_add_tcPr()
            else:
                parent = table.rows[0]._tr.get_or_add_trPr()
            parent.append(OxmlElement(f"w:{name}"))
            buffer = BytesIO()
            document.save(buffer)
            with self.subTest(attribute=name), self.assertRaises(DocumentExtractionError):
                extract_text(buffer.getvalue(), "bad.docx")

    def test_docx_merged_text_budget_is_checked_before_repetition(self):
        from unittest.mock import patch

        with patch("sw_bot.integrations.documents.extract.MAX_TEXT_CHARACTERS", 50):
            with self.assertRaises(DocumentExtractionError):
                extract_text(self.docx_table([3], text="x" * 20), "bad.docx")

    def test_txt_decodes_unicode_and_rejects_binary_or_invalid_encoding(self):
        self.assertEqual(extract_text("ИМЯ: Куби".encode("utf-8-sig"), "Анкета.TXT"), "ИМЯ: Куби")
        for data, name in [(b"\x00binary", "x.txt"), (b"\xff\x00bad", "x.txt"), (b"data", "x.exe"), (b" ", "x.txt")]:
            with self.subTest(name=name), self.assertRaises(DocumentExtractionError):
                extract_text(data, name)

    def test_upload_size_limit_is_checked_before_parsing(self):
        with self.assertRaises(DocumentExtractionError):
            extract_text(b"x" * (10 * 1024 * 1024 + 1), "big.txt")

    def test_docx_preserves_body_table_and_line_break_order(self):
        from docx import Document

        document = Document()
        document.add_paragraph("ИМЯ: Куби\nРост: 170 см")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Кошелёк"
        table.cell(0, 1).text = "4398"
        document.add_paragraph("Последний раздел")
        buffer = BytesIO()
        document.save(buffer)
        self.assertEqual(
            extract_text(buffer.getvalue(), "x.docx"), "ИМЯ: Куби\nРост: 170 см\nКошелёк\t4398\nПоследний раздел"
        )

    def pdf_with_text(self, commands):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        content = DecodedStreamObject()
        content.set_data(commands)
        page[NameObject("/Contents")] = content
        buffer = BytesIO()
        writer.write(buffer)
        return buffer.getvalue()

    def test_pdf_rejoins_separately_positioned_words_and_bullets(self):
        pdf = self.pdf_with_text(
            b"BT /F1 12 Tf 10 150 Td (Name:) Tj 0 -20 Td ET\n"
            b"BT /F1 12 Tf 48 150 Td (Kubi) Tj ET\n"
            b"BT /F1 12 Tf 10 130 Td (\\225) Tj 0 -20 Td ET\n"
            b"BT /F1 12 Tf 22 130 Td (Kunai) Tj ET"
        )
        lines = [" ".join(line.split()) for line in extract_text(pdf, "x.pdf").splitlines()]
        self.assertEqual(lines, ["Name: Kubi", "• Kunai"])

    def test_pdf_text_layer_is_read_but_blank_encrypted_and_long_pdf_are_rejected(self):
        from pypdf import PdfWriter

        pdf = self.pdf_with_text(b"BT /F1 12 Tf 10 100 Td (Name: Kubi) Tj ET")
        self.assertEqual(extract_text(pdf, "x.pdf"), "Name: Kubi")
        for variant in ("blank", "encrypted", "too_many_pages"):
            invalid = PdfWriter()
            for _ in range(101 if variant == "too_many_pages" else 1):
                invalid.add_blank_page(width=200, height=200)
            if variant == "encrypted":
                invalid.encrypt("secret")
            buffer = BytesIO()
            invalid.write(buffer)
            with self.subTest(variant=variant), self.assertRaises(DocumentExtractionError):
                extract_text(buffer.getvalue(), "x.pdf")

    def test_corrupt_supported_documents_raise_a_user_error(self):
        for file_name in ("x.docx", "x.pdf"):
            with self.subTest(file_name=file_name), self.assertRaises(DocumentExtractionError):
                extract_text(b"broken document", file_name)

    def test_malformed_xml_inside_docx_is_reported_as_an_unreadable_document(self):
        from docx import Document

        original = BytesIO()
        Document().save(original)
        broken = BytesIO()
        with ZipFile(original) as archive, ZipFile(broken, "w") as output:
            for entry in archive.infolist():
                output.writestr(
                    entry.filename, b"<broken>" if entry.filename == "word/document.xml" else archive.read(entry)
                )
        with self.assertRaises(DocumentExtractionError):
            extract_text(broken.getvalue(), "x.docx")


if __name__ == "__main__":
    unittest.main()
