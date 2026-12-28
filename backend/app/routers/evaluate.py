from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.deps import get_client_id
from app.models.schemas import EvaluationResponse
from app.routers.cv import CV_CONSENT_VERSION, read_pdf, require_cv_consent
from app.services.eval_cache import cache_key, for_upload, get_cached, put_cached
from app.services.evaluator import evaluate_cv
from app.services.history import save_record
from app.services.privacy import ensure_current_policy, mask_contacts, start_cv

router = APIRouter(prefix="/api/evaluate", tags=["Evaluate"])


def _save_evaluation(db: Session, client_id: str, result: EvaluationResponse, key: str) -> EvaluationResponse:
    result.evaluation_id = save_record(
        db, client_id, "evaluation", result.filename, result,
        field_id=result.field_id, score=result.overall_score, cache_key=key, consent_version=CV_CONSENT_VERSION,
    )
    return result


@router.post("", response_model=EvaluationResponse)
async def evaluate_endpoint(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    field_id: str = Form(...),
    consent: bool = Form(False),
    private_mode: bool = Form(False),
    refresh: bool = Query(False, description="Skip the cache and re-evaluate"),
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    require_cv_consent(consent)
    response.headers["Cache-Control"] = "private, no-store"
    user_id = int(client_id.removeprefix("user-"))
    policy = start_cv(db, user_id)
    text, pages = await read_pdf(file, field_id=field_id)
    ensure_current_policy(db, user_id, policy, writing=False)
    if policy.mask:
        text = mask_contacts(db, user_id, text)
    filename = file.filename
    if private_mode:
        db.rollback()
        result = await evaluate_cv(text, field_id, filename, pages)
        ensure_current_policy(db, user_id, policy, writing=False)
        return result.model_copy(update={"evaluation_id": None})

    key = cache_key(text, field_id, pages, client_id + (":mask-v1" if policy.mask else ""))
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
