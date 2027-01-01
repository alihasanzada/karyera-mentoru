from io import BytesIO
from subprocess import CompletedProcess
from unittest.mock import AsyncMock
from zipfile import ZipFile

from PIL import Image, ImageDraw
import pytest

from app.routers import evaluate
from app.services import pdf_ocr
from app.services.cv_text import CVTextError, extract_docx
from app.services.pdf_parser import PDFParseError, extract_text_from_pdf
from app.services.rubric import run_code_checks
from test_api import api, evaluation, signup


def docx_xml(paragraphs):
    return ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body>{paragraphs}</w:body></w:document>')


def docx(xml, *, macro=False):
    stream = BytesIO()
    with ZipFile(stream, "w") as package:
        package.writestr("[Content_Types].xml", "<Types/>")
        package.writestr("word/document.xml", xml)
        if macro:
            package.writestr("word/vbaProject.bin", "fixture")
    return stream.getvalue()


def test_safe_docx_text_extraction_preserves_document_order():
    content = docx(docx_xml(
        '<w:p><w:r><w:t>Əliyev</w:t><w:tab/><w:t>Python</w:t></w:r></w:p>'
        '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Proyekt</w:t></w:r></w:p></w:tc></w:tr></w:tbl>',
    ))
    assert extract_docx(content) == "Əliyev\tPython\nProyekt"
    for invalid in (b"%PDF invalid", docx("<fake/>"), docx(docx_xml(""), macro=True),
                    docx('<!DOCTYPE document [<!ENTITY cv "bad">]>' + docx_xml(""))):
        with pytest.raises(CVTextError):
            extract_docx(invalid)


def test_unpaginated_text_does_not_get_a_fabricated_page_count():
    check = run_code_checks("Fictional text " * 1000, 0, [])["s_length"]
    assert check.ratio == 0.0
    assert "Səhifə sayı məlum deyil" in check.evidence


def test_preview_and_evaluate_docx_or_text_require_expected_consent(api, evaluation, monkeypatch):
    client, _ = api
    owner = signup(client, "intake-preview@example.com")
    provider = AsyncMock(side_effect=lambda text, field, filename, pages: evaluation.model_copy(update={"filename": filename}))
    monkeypatch.setattr(evaluate, "evaluate_cv", provider)
    cv = docx(docx_xml("<w:p><w:r><w:t>Fictional CV</w:t></w:r></w:p>"))
    files = {"file": ("sample.docx", cv, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    form = {"field_id": "cybersecurity"}
    preview = client.post("/api/evaluate/preview", files=files, data=form, cookies=owner)
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.json()["preview"] == "Fictional CV"
    assert client.get("/api/history", cookies=owner).json() == []
    assert client.post("/api/evaluate", files=files, data=form, cookies=owner).status_code == 422
    assert client.post("/api/evaluate/preview", files=files, data={**form, "pasted_text": "Second source"},
                       cookies=owner).status_code == 422
    assert client.post("/api/evaluate/preview", data={**form, "pasted_text": "Only text"}, cookies=owner).json()[
        "preview"] == "Only text"
    provider.assert_not_called()
    response = client.post("/api/evaluate", files=files, data={**form, "consent": True}, cookies=owner)
    assert response.status_code == 200
    assert response.json()["filename"] == "sample.docx"
    provider.assert_awaited_once()


def test_duplicate_and_truncation_require_review_and_are_account_scoped(api, evaluation, monkeypatch):
    client, _ = api
    owner = signup(client, "review-owner@example.com")
    other = signup(client, "review-other@example.com")
    provider = AsyncMock(side_effect=lambda text, field, filename, pages: evaluation.model_copy(update={"filename": filename}))
    monkeypatch.setattr(evaluate, "evaluate_cv", provider)
    form = {"field_id": "cybersecurity", "consent": True, "require_review": True, "pasted_text": "Synthetic " * 1700}

    response = client.post("/api/evaluate", data=form, cookies=owner)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "cv-review", "duplicate": False, "truncated": True, "limit": 15000}
    provider.assert_not_called()
    assert client.post("/api/evaluate", data={**form, "reviewed": True}, cookies=owner).status_code == 200
    response = client.post("/api/evaluate", data=form, cookies=owner)
    assert response.json()["detail"]["duplicate"]
    for cookies, private in ((other, False), (owner, True)):
        response = client.post("/api/evaluate/preview", data={**form, "private_mode": private}, cookies=cookies)
        assert not response.json()["duplicate"] and len(response.json()["preview"]) == 15000
    assert client.post("/api/evaluate", data={**form, "reviewed": True}, cookies=owner).status_code == 200
    provider.assert_awaited_once()


def test_scanned_pdf_renders_a_bounded_image_and_uses_local_ocr(monkeypatch):
    output = BytesIO()
    image = Image.new("RGB", (900, 650), "white")
    ImageDraw.Draw(image).text((30, 30), "Fictional CV", fill="black")
    image.save(output, format="PDF")
    scanned = output.getvalue()
    monkeypatch.setattr(pdf_ocr.settings, "cv_ocr_command", "")
    with pytest.raises(PDFParseError, match="OCR"):
        extract_text_from_pdf(scanned)
    monkeypatch.setattr(pdf_ocr.settings, "cv_ocr_command", "fixture-only")
    monkeypatch.setattr(pdf_ocr.shutil, "which", lambda _: "fixture-only")

    def recognize(args, *, input, timeout, env, **kwargs):
        assert args[:3] == ["fixture-only", "stdin", "stdout"]
        assert "GEMINI_API_KEY" not in env
        assert 0 < timeout <= 10
        with Image.open(BytesIO(input)) as rendered:
            assert max(rendered.size) <= 2401
        return CompletedProcess(args, 0, stdout=b"Scanned fictional CV")

    monkeypatch.setattr(pdf_ocr.subprocess, "run", recognize)
    assert extract_text_from_pdf(scanned) == ("Scanned fictional CV", 1)
