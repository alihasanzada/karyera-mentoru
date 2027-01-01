from fastapi import APIRouter, File, Form, HTTPException, UploadFile, Depends
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from app.db.database import get_db
from app.deps import get_client_id
from app.services.history import save_record
from app.config import settings
from app.models.schemas import AnalyzeResponse, UploadResponse
from app.services.ai_analyzer import analyze_cv
from app.services.cv_text import CVTextError, extract_docx, validate_text
from app.services.matcher import ROLES
from app.services.pdf_parser import PDFParseError, extract_text_from_pdf
from app.services.privacy import ensure_current_policy, mask_contacts, start_cv

from app.services.provider_budget import provider_budget_scope

router = APIRouter(prefix="/api/cv", tags=["CV"])


CV_CONSENT_VERSION = "2026-12-v1"


def require_cv_consent(consent: bool) -> None:
    if not consent:
        raise HTTPException(422, "CV məlumatlarının emalı üçün razılıq tələb olunur.")


async def read_pdf(file: UploadFile, *, field_id: str | None = None) -> tuple[str, int]:
    """Validate the requested specialty, if supplied, then read the PDF."""
    if field_id is not None and field_id not in ROLES:
        raise HTTPException(400, "Naməlum ixtisas. Siyahıdan ixtisas seç.")

    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Yalnız PDF faylı qəbul olunur.")

    if len(file.filename or "") > 255:
        raise HTTPException(400, "Fayl adı maksimum 255 simvol ola bilər.")

    content = await _read_bytes(file)
    if not content.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Bu fayl həqiqi PDF deyil.")

    try:
        return await run_in_threadpool(extract_text_from_pdf, content)
    except PDFParseError as e:
        raise HTTPException(status_code=422, detail=str(e))


async def _read_bytes(file: UploadFile) -> bytes:
    limit = settings.max_upload_mb * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, f"Fayl çox böyükdür (maksimum {settings.max_upload_mb} MB).")
    return content


async def read_cv_source(file: UploadFile | None, pasted: str | None, field_id: str, pdf_reader=read_pdf):
    if field_id not in ROLES:
        raise HTTPException(400, "Naməlum ixtisas. Siyahıdan ixtisas seç.")
    if (file is None) == (pasted is None):
        raise HTTPException(422, "Bir CV faylı seç və ya CV mətnini yapışdır.")
    try:
        if pasted is not None:
            return validate_text(pasted), 0, "CV mətni.txt"
        filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if len(filename) > 255:
            raise HTTPException(400, "CV faylının adı çox uzundur.")
        if filename.lower().endswith(".pdf"):
            text, pages = await pdf_reader(file, field_id=field_id)
            return validate_text(text), pages, filename
        if filename.lower().endswith(".docx"):
            return await run_in_threadpool(extract_docx, await _read_bytes(file)), 0, filename
        raise HTTPException(400, "Yalnız PDF və DOCX faylları qəbul olunur.")
    except CVTextError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/upload", response_model=UploadResponse)
async def upload_cv(file: UploadFile = File(...), consent: bool = Form(False), client_id: str = Depends(get_client_id),
                    db: Session = Depends(get_db)):
    require_cv_consent(consent)
    user_id = int(client_id.removeprefix("user-"))
    policy = start_cv(db, user_id)
    text, pages = await read_pdf(file)
    ensure_current_policy(db, user_id, policy, writing=False)
    if policy.mask:
        text = mask_contacts(db, user_id, text)
    return UploadResponse(
        filename=file.filename, pages=pages, characters=len(text), text=text
    )


@router.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(provider_budget_scope)])
async def analyze_cv_endpoint(
    file: UploadFile = File(...),
    consent: bool = Form(False),
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    require_cv_consent(consent)
    user_id = int(client_id.removeprefix("user-"))
    policy = start_cv(db, user_id)
    text, pages = await read_pdf(file)
    ensure_current_policy(db, user_id, policy, writing=False)
    if policy.mask:
        text = mask_contacts(db, user_id, text)
    db.rollback()
    analysis = await analyze_cv(text)
    ensure_current_policy(db, user_id, policy, writing=True)
    result = AnalyzeResponse(filename=file.filename, pages=pages, analysis=analysis)
    save_record(db, client_id, "cv", file.filename, result, score=analysis.cv_score, consent_version=CV_CONSENT_VERSION)
    return result
