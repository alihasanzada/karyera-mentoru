from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app.services import pdf_parser
from app.services.pdf_parser import _clean


def test_page_marker_removed():
    assert _clean("Salam\nSəhifə 1 / 1\n2020 - 2023") == "Salam\n2020 - 2023"


def test_pdf_stops_extracting_pages_once_text_budget_is_exhausted(monkeypatch):
    def unexpected_page():
        pytest.fail("Parser continued beyond the text budget")

    large_page = SimpleNamespace(extract_text=lambda: "a" * 40_000)
    pages = [large_page, large_page, SimpleNamespace(extract_text=unexpected_page)]
    monkeypatch.setattr(pdf_parser.pdfplumber, "open", lambda _: nullcontext(SimpleNamespace(pages=pages)))
    with pytest.raises(pdf_parser.PDFParseError, match="60 000"):
        pdf_parser.extract_text_from_pdf(b"synthetic")


def test_pdf_applies_same_text_budget_after_ocr(monkeypatch):
    pages = [SimpleNamespace(extract_text=lambda: "", images=[object()])]
    monkeypatch.setattr(pdf_parser.pdfplumber, "open", lambda _: nullcontext(SimpleNamespace(pages=pages)))
    monkeypatch.setattr(pdf_parser, "read_scanned_pages", lambda *_: {0: "a" * 60_001})
    with pytest.raises(pdf_parser.PDFParseError, match="60 000"):
        pdf_parser.extract_text_from_pdf(b"synthetic")