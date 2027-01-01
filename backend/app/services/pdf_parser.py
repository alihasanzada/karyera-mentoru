import io
import logging
import re

import pdfplumber

from app.services.cv_text import MAX_INPUT_CHARS
from app.services.pdf_ocr import OCRError, read_scanned_pages

logging.getLogger("pdfminer").setLevel(logging.ERROR)

PAGE_MARKER = re.compile(
    r"^\s*(?:Səhifə|Page|Seite|Стр\.?)\s*\d+\s*(?:/|of|из)\s*\d+\s*$", re.IGNORECASE
)
MAX_PDF_PAGES = 20
TEXT_LIMIT_ERROR = f"CV mətni maksimum {MAX_INPUT_CHARS:,} simvol ola bilər.".replace(",", " ")


class PDFParseError(Exception):
    """For errors encountered while reading PDFs."""


def _clean(text: str) -> str:
    """'Deletes lines like 'Page 1 / 1'."""
    kept = [ln for ln in text.splitlines() if not PAGE_MARKER.match(ln)]
    return "\n".join(kept).strip()


def extract_text_from_pdf(file_bytes: bytes) -> tuple[str, int]:
    """Extract text from PDF bytes. Returns (text, page_count)."""
    pages_text = []
    scans = []
    characters = 0
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            page_count = len(pdf.pages)
            if page_count > MAX_PDF_PAGES:
                raise PDFParseError(f"CV maksimum {MAX_PDF_PAGES} səhifə ola bilər.")
            for index, page in enumerate(pdf.pages):
                text = _clean(page.extract_text() or "")
                characters += len(text)
                if characters > MAX_INPUT_CHARS:
                    raise PDFParseError(TEXT_LIMIT_ERROR)
                pages_text.append(text)
                if not text.strip() and page.images:
                    scans.append(index)
    except PDFParseError:
        raise
    except Exception as e:
        raise PDFParseError("PDF faylını oxumaq mümkün olmadı.") from e

    if scans:
        try:
            for index, text in read_scanned_pages(file_bytes, scans).items():
                pages_text[index] = text
        except OCRError as error:
            raise PDFParseError(str(error)) from error
    full_text = _clean("\n".join(pages_text))
    if len(full_text) > MAX_INPUT_CHARS:
        raise PDFParseError(TEXT_LIMIT_ERROR)
    if not full_text:
        raise PDFParseError(
            "PDF-dən mətn çıxarıla bilmədi. Fayl skan edilmiş şəkil ola bilər."
        )
    return full_text, page_count
