import io
import logging

import magic

logger = logging.getLogger(__name__)

PDF_TYPES = {"application/pdf"}
IMAGE_TYPES = {
    "image/jpeg",
    "image/png",
    "image/tiff",
    "image/bmp",
    "image/gif",
    "image/webp",
}
DOCX_TYPES = {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
XLSX_TYPES = {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
TEXT_TYPES = {"text/plain"}
HTML_TYPES = {"text/html", "application/xhtml+xml"}


def detect_mime_type(data: bytes) -> str:
    raw = magic.from_buffer(data, mime=True)
    return raw.split(";")[0].strip()


def extract(data: bytes, mime_type: str) -> tuple[str | None, float, str | None]:
    """
    Extract text from file bytes.

    Returns:
        (extracted_text, confidence, error_reason)
        - confidence: 0.0–1.0
        - extracted_text: None when not readable
        - error_reason: human-readable explanation on failure
    """
    try:
        if mime_type in PDF_TYPES:
            return _extract_pdf(data)
        elif mime_type in IMAGE_TYPES:
            return _extract_image(data)
        elif mime_type in DOCX_TYPES:
            return _extract_docx(data)
        elif mime_type in XLSX_TYPES:
            return _extract_xlsx(data)
        elif mime_type in TEXT_TYPES:
            return _extract_text(data)
        elif mime_type in HTML_TYPES:
            return _extract_html(data)
        else:
            return None, 0.0, f"Unsupported file type: {mime_type}"
    except Exception as e:
        logger.exception("Extraction error for mime_type=%s", mime_type)
        return None, 0.0, str(e)


# ---------------------------------------------------------------------------
# Per-format extractors
# ---------------------------------------------------------------------------

def _extract_pdf(data: bytes) -> tuple[str | None, float, str | None]:
    import pdfplumber

    text_parts: list[str] = []

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        total_pages = len(pdf.pages)
        if total_pages == 0:
            ocr_text, ocr_conf, ocr_err = _extract_pdf_ocr(data)
            if ocr_text:
                return ocr_text, ocr_conf, ocr_err
            return None, 0.0, ocr_err or "PDF has no pages"

        for page in pdf.pages:
            page_text = page.extract_text(x_tolerance=3, y_tolerance=3) or ""
            text_parts.append(page_text)

    full_text = "\n\n".join(text_parts).strip()
    chars_per_page = len(full_text) / total_pages if total_pages else 0

    if chars_per_page < 50:
        # Likely scanned — try OCR
        ocr_text, ocr_conf, ocr_err = _extract_pdf_ocr(data)
        if ocr_text:
            return ocr_text, ocr_conf, ocr_err
        if not full_text:
            return None, 0.0, ocr_err or "No extractable text found in PDF"

    confidence = min(1.0, chars_per_page / 100)
    return full_text, confidence, None


def _extract_pdf_ocr(data: bytes) -> tuple[str | None, float, str | None]:
    try:
        import pytesseract
        from pdf2image import convert_from_bytes
    except ImportError as e:
        return None, 0.0, f"OCR dependency missing: {e}"

    try:
        images = convert_from_bytes(data, dpi=200)
    except Exception as e:
        return None, 0.0, f"Could not render PDF pages for OCR: {e}"

    text_parts: list[str] = []
    confidences: list[float] = []

    for image in images:
        page_text = pytesseract.image_to_string(image, lang="ell+eng")
        text_parts.append(page_text)

        data_dict = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT, lang="ell+eng")
        word_confs = [
            int(c)
            for w, c in zip(data_dict["text"], data_dict["conf"])
            if w.strip() and int(c) > -1
        ]
        if word_confs:
            confidences.append(sum(word_confs) / len(word_confs))

    full_text = "\n\n".join(text_parts).strip()
    confidence = (sum(confidences) / len(confidences) / 100) if confidences else 0.0

    if not full_text:
        return None, 0.0, "No text found via OCR"

    return full_text, confidence, None


def _extract_image(data: bytes) -> tuple[str | None, float, str | None]:
    import pytesseract
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(data))
    except Exception as e:
        return None, 0.0, f"Could not open image: {e}"

    data_dict = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT, lang="ell+eng")
    word_confs = [
        int(c)
        for w, c in zip(data_dict["text"], data_dict["conf"])
        if w.strip() and int(c) > -1
    ]

    if not word_confs:
        return None, 0.0, "No text found in image"

    text = pytesseract.image_to_string(image, lang="ell+eng").strip()
    confidence = sum(word_confs) / (len(word_confs) * 100)

    if not text:
        return None, 0.0, "No text found in image"

    return text, confidence, None


def _extract_docx(data: bytes) -> tuple[str | None, float, str | None]:
    from docx import Document

    try:
        doc = Document(io.BytesIO(data))
    except Exception as e:
        return None, 0.0, f"Could not open DOCX: {e}"

    parts: list[str] = []

    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text)

    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
            if row_text:
                parts.append(row_text)

    text = "\n".join(parts).strip()
    if not text:
        return None, 0.0, "No text content found in DOCX"

    return text, 1.0, None


def _extract_xlsx(data: bytes) -> tuple[str | None, float, str | None]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        return None, 0.0, f"Could not open XLSX: {e}"

    parts: list[str] = []

    for sheet in wb.worksheets:
        sheet_lines: list[str] = [f"## {sheet.title}"]
        for row in sheet.iter_rows(values_only=True):
            row_text = " | ".join(str(v) for v in row if v is not None)
            if row_text:
                sheet_lines.append(row_text)
        if len(sheet_lines) > 1:
            parts.extend(sheet_lines)

    text = "\n".join(parts).strip()
    if not text:
        return None, 0.0, "No content found in XLSX"

    return text, 1.0, None


def _extract_text(data: bytes) -> tuple[str | None, float, str | None]:
    for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
        try:
            text = data.decode(encoding).strip()
            if text:
                return text, 1.0, None
        except (UnicodeDecodeError, AttributeError):
            continue

    return None, 0.0, "Could not decode text file with any supported encoding"


def _extract_html(data: bytes) -> tuple[str | None, float, str | None]:
    from bs4 import BeautifulSoup

    html: str | None = None
    for encoding in ("utf-8", "latin-1"):
        try:
            html = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue

    if html is None:
        return None, 0.0, "Could not decode HTML file"

    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)

    if len(text) < 10:
        return None, 0.0, "No meaningful text found in HTML"

    confidence = min(1.0, len(text) / 500)
    return text, confidence, None
