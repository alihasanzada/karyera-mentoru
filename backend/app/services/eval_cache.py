import hashlib
import json

from sqlalchemy.orm import Session

from app.db.database import upsert
from app.db.db_models import EvaluationCache
from app.models.schemas import EvaluationResponse
from app.services.rubric import SCORING_VERSION


def cache_key(cv_text: str, field_id: str, pages: int, client_id: str = "") -> str:
    # Preserve punctuation, case and line breaks: they can change CV scoring.
    payload = json.dumps([SCORING_VERSION, client_id, field_id, pages, cv_text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_cached(db: Session, key: str, filename: str, pages: int) -> EvaluationResponse | None:
    row = db.get(EvaluationCache, key)
    if row is None:
        return None
    try:
        result = EvaluationResponse.model_validate_json(row.result_json)
    except ValueError:
        return None
    return for_upload(result, filename, pages)


def for_upload(result: EvaluationResponse, filename: str, pages: int) -> EvaluationResponse:
    match = result.match.model_copy(update={"filename": filename, "pages": pages})
    return result.model_copy(update={"evaluation_id": None, "filename": filename, "pages": pages, "match": match})


def put_cached(db: Session, key: str, result: EvaluationResponse) -> None:
    anonymous = for_upload(result, "", result.pages)
    data = anonymous.model_dump_json()
    statement = upsert(db.get_bind(), EvaluationCache).values(key=key, result_json=data)
    db.execute(statement.on_conflict_do_update(
        index_elements=[EvaluationCache.key], set_={"result_json": statement.excluded.result_json},
    ))
