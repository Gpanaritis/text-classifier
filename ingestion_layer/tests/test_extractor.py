import io

import pytest

from app.services.extractor import detect_mime_type, extract


class TestDetectMimeType:
    def test_detects_text_plain(self, mocker):
        mocker.patch("app.services.extractor.magic.from_buffer", return_value="text/plain")
        assert detect_mime_type(b"Hello") == "text/plain"

    def test_strips_charset_parameter(self, mocker):
        mocker.patch("app.services.extractor.magic.from_buffer", return_value="text/plain; charset=utf-8")
        assert detect_mime_type(b"Hello") == "text/plain"

    def test_detects_pdf(self, mocker):
        mocker.patch("app.services.extractor.magic.from_buffer", return_value="application/pdf")
        assert detect_mime_type(b"%PDF") == "application/pdf"


class TestExtractText:
    def test_utf8_plain_text(self):
        data = "Hello, World!".encode("utf-8")
        text, confidence, error = extract(data, "text/plain")
        assert text == "Hello, World!"
        assert confidence == 1.0
        assert error is None

    def test_latin1_plain_text(self):
        data = "café résumé".encode("latin-1")
        text, confidence, error = extract(data, "text/plain")
        assert text is not None
        assert "caf" in text
        assert confidence == 1.0

    def test_returns_error_for_unsupported_type(self):
        text, confidence, error = extract(b"\x00\x01\x02binary", "application/octet-stream")
        assert text is None
        assert confidence == 0.0
        assert "Unsupported file type" in error
        assert "application/octet-stream" in error

    def test_extraction_exception_is_caught(self, mocker):
        mocker.patch("app.services.extractor._extract_text", side_effect=RuntimeError("disk error"))
        text, confidence, error = extract(b"hello", "text/plain")
        assert text is None
        assert confidence == 0.0
        assert "disk error" in error


class TestExtractHtml:
    def test_extracts_body_text(self):
        html = b"<html><body><p>This is a longer paragraph of meaningful content here.</p></body></html>"
        text, confidence, error = extract(html, "text/html")
        assert text is not None
        assert "meaningful content" in text
        assert error is None

    def test_strips_script_tags(self):
        html = b"<html><body><script>var secret = 1;</script><p>Visible text that should show up in output.</p></body></html>"
        text, confidence, error = extract(html, "text/html")
        assert "var secret" not in text
        assert "Visible text" in text

    def test_strips_style_tags(self):
        html = b"<html><body><style>.foo { color: red; }</style><p>Some actual content here with enough chars.</p></body></html>"
        text, confidence, error = extract(html, "text/html")
        assert ".foo" not in text
        assert "actual content" in text

    def test_returns_none_for_nearly_empty_html(self):
        html = b"<html><body><p>Hi</p></body></html>"
        text, confidence, error = extract(html, "text/html")
        assert text is None
        assert confidence == 0.0

    def test_confidence_capped_at_1(self):
        long_text = "word " * 500
        html = f"<html><body><p>{long_text}</p></body></html>".encode()
        text, confidence, error = extract(html, "text/html")
        assert confidence <= 1.0


class TestExtractDocx:
    def test_extracts_paragraph_text(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph("This is a test document with paragraph content.")
        buf = io.BytesIO()
        doc.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        assert text is not None
        assert "test document" in text
        assert confidence == 1.0
        assert error is None

    def test_extracts_table_content(self):
        from docx import Document
        doc = Document()
        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Column A"
        table.cell(0, 1).text = "Column B"
        buf = io.BytesIO()
        doc.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        assert "Column A" in text
        assert "Column B" in text

    def test_returns_error_for_empty_docx(self):
        from docx import Document
        doc = Document()
        buf = io.BytesIO()
        doc.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        assert text is None
        assert error is not None


class TestExtractXlsx:
    def test_extracts_cell_values(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws["A1"] = "Name"
        ws["B1"] = "Score"
        ws["A2"] = "Alice"
        ws["B2"] = 95
        buf = io.BytesIO()
        wb.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        assert text is not None
        assert "Alice" in text
        assert "95" in text
        assert confidence == 1.0
        assert error is None

    def test_includes_sheet_title(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Results"
        ws["A1"] = "data"
        buf = io.BytesIO()
        wb.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        assert "Results" in text

    def test_returns_error_for_empty_xlsx(self):
        from openpyxl import Workbook
        wb = Workbook()
        buf = io.BytesIO()
        wb.save(buf)

        text, confidence, error = extract(
            buf.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        assert text is None
        assert error is not None
