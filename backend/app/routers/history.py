import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session, load_only

from app.db.database import get_db
from app.db.db_models import AnalysisRecord
from app.deps import get_client_id
from app.models.schemas import HistoryDetail, HistoryItem, HistoryUpdate
from app.services.history import MAX_PER_CLIENT, delete_analysis_cache, delete_roadmaps

router = APIRouter(prefix="/api/history", tags=["History"])


def _item(r: AnalysisRecord) -> dict:
    return dict(
        id=r.id,
        kind=r.kind,
        field_id=r.field_id,
        filename=r.filename,
        title=r.title,
        favorite=bool(r.favorite),
        score=r.score,
        created_at=r.created_at.isoformat() + "Z",  # UTC
    )


def _get_own(db: Session, client_id: str, record_id: int) -> AnalysisRecord:
    record = db.scalar(
        select(AnalysisRecord).where(
            AnalysisRecord.id == record_id, AnalysisRecord.client_id == client_id
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Nəticə tapılmadı.")
    return record


@router.get("", response_model=list[HistoryItem])
def list_history(
    kind: Literal["evaluation", "cv", "match"] | None = None,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    query = select(AnalysisRecord).options(load_only(
        AnalysisRecord.id, AnalysisRecord.kind, AnalysisRecord.field_id,
        AnalysisRecord.filename, AnalysisRecord.title, AnalysisRecord.favorite, AnalysisRecord.score, AnalysisRecord.created_at,
        raiseload=True,
    )).where(AnalysisRecord.client_id == client_id)
    if kind is not None:
        query = query.where(AnalysisRecord.kind == kind)
    rows = db.scalars(query.order_by(AnalysisRecord.id.desc()).limit(MAX_PER_CLIENT)).all()
    return [_item(r) for r in rows]


@router.get("/{record_id}", response_model=HistoryDetail)
def get_history(record_id: int, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    r = _get_own(db, client_id, record_id)
    return {**_item(r), "result": json.loads(r.result_json)}


@router.patch("/{record_id}", response_model=HistoryItem)
def update_history(record_id: int, data: HistoryUpdate, client_id: str = Depends(get_client_id),
                   db: Session = Depends(get_db)):
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "Analiz adı və ya sevimli statusunu göndər.")
    record = db.scalar(update(AnalysisRecord).where(
        AnalysisRecord.id == record_id, AnalysisRecord.client_id == client_id,
        AnalysisRecord.kind == "evaluation",
    ).values(**changes).returning(AnalysisRecord))
    if record is None:
        raise HTTPException(404, "Nəticə tapılmadı.")
    result = _item(record)
    db.commit()
    return result


@router.delete("/{record_id}")
def delete_history(record_id: int, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    r = _get_own(db, client_id, record_id)
    delete_roadmaps(db, client_id, [record_id])
    delete_analysis_cache(db, client_id, [record_id])
    db.delete(r)
    db.commit()
    return {"deleted": record_id}
