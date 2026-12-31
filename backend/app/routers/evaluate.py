from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord
from app.deps import get_client_id
from app.models.schemas import EvaluationResponse
from app.routers.cv import CV_CONSENT_VERSION, read_cv_source, read_pdf, require_cv_consent
from app.services.ai_analyzer import MAX_CV_CHARS
from app.services.eval_cache import cache_key, for_upload, get_cached, put_cached
from app.services.evaluator import evaluate_cv
from app.services.history import save_record
from app.services.privacy import ensure_current_policy, mask_contacts, start_cv

from app.services.provider_budget import provider_budget_scope

router = APIRouter(prefix="/api/evaluate", tags=["Evaluate"])


def _save_evaluation(db: Session, client_id: str, result: EvaluationResponse, key: str) -> EvaluationResponse:
    result.evaluation_id = save_record(
        db, client_id, "evaluation", result.filename, result,
        field_id=result.field_id, score=result.overall_score, cache_key=key, consent_version=CV_CONSENT_VERSION,
    )
    return result


async def _prepare_cv(db: Session, client_id: str, file: UploadFile | None, pasted: str | None, field_id: str):
    user_id = int(client_id.removeprefix("user-"))
    policy = start_cv(db, user_id)
    db.rollback()
    text, pages, filename = await read_cv_source(file, pasted, field_id, read_pdf)
    ensure_current_policy(db, user_id, policy, writing=False)
    if policy.mask:
        text = mask_contacts(db, user_id, text)
    return user_id, policy, text, pages, filename


def _duplicate(db: Session, client_id: str, key: str | None) -> bool:
    return key is not None and db.scalar(select(AnalysisRecord.id).where(
        AnalysisRecord.client_id == client_id, AnalysisRecord.kind == "evaluation", AnalysisRecord.cache_key == key,
    ).limit(1)) is not None


@router.post("/preview")
async def preview_cv(
    response: Response,
    file: UploadFile | None = File(None),
    pasted_text: str | None = Form(None),
    field_id: str = Form(...),
    private_mode: bool = Form(False),
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    _, policy, text, pages, filename = await _prepare_cv(db, client_id, file, pasted_text, field_id)
    key = None if private_mode else cache_key(text, field_id, pages, client_id + (":mask-v1" if policy.mask else ""))
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "filename": filename, "pages": pages, "characters": len(text), "limit": MAX_CV_CHARS,
        "preview": text[:MAX_CV_CHARS], "truncated": len(text) > MAX_CV_CHARS,
        "duplicate": _duplicate(db, client_id, key),
    }


@router.post("", response_model=EvaluationResponse, dependencies=[Depends(provider_budget_scope)])
async def evaluate_endpoint(
    request: Request,
    response: Response,
    file: UploadFile | None = File(None),
    pasted_text: str | None = Form(None),
    field_id: str = Form(...),
    consent: bool = Form(False),
    private_mode: bool = Form(False),
    require_review: bool = Form(False),
    reviewed: bool = Form(False),
    refresh: bool = Query(False, description="Skip the cache and re-evaluate"),
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    require_cv_consent(consent)
    response.headers["Cache-Control"] = "private, no-store"
    user_id, policy, text, pages, filename = await _prepare_cv(db, client_id, file, pasted_text, field_id)
    key = None if private_mode else cache_key(text, field_id, pages, client_id + (":mask-v1" if policy.mask else ""))
    if require_review and not reviewed:
        duplicate = _duplicate(db, client_id, key)
        truncated = len(text) > MAX_CV_CHARS
        if duplicate or truncated:
            raise HTTPException(409, {
                "code": "cv-review", "duplicate": duplicate, "truncated": truncated, "limit": MAX_CV_CHARS,
            }, headers={"Cache-Control": "private, no-store"})
    if private_mode:
        db.rollback()
        result = await evaluate_cv(text, field_id, filename, pages)
        ensure_current_policy(db, user_id, policy, writing=False)
        return result.model_copy(update={"evaluation_id": None})

    cached = None if refresh else get_cached(db, key, filename, pages)
    if cached is not None:
        ensure_current_policy(db, user_id, policy, writing=True)
        return _save_evaluation(db, client_id, cached, key)

    bind = db.get_bind()
    db.rollback()

    async def generate() -> EvaluationResponse:
        result = await evaluate_cv(text, field_id, filename, pages)
        # The shared work can outlive its initiating request and its DB session.
        with Session(bind=bind) as writer:
            ensure_current_policy(writer, user_id, policy, writing=True)
            put_cached(writer, key, result)
            return _save_evaluation(writer, client_id, result, key)

    result = await request.app.state.evaluations.run((bind, key, policy.revision), generate)
    if result.filename != filename:
        ensure_current_policy(db, user_id, policy, writing=True)
        return _save_evaluation(db, client_id, for_upload(result, filename, pages), key)
    return result
