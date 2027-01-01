import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, RoadmapRecord, RoadmapCompletion
from app.deps import get_client_id
from app.models.schemas import HistoryDetail, HistoryItem, LegacyRoadmapOutput
from app.services.roadmap import read_plan
from app.services.history import MAX_PER_CLIENT, delete_analysis_cache, delete_roadmaps, lock_history_owner

router = APIRouter(prefix="/api/history", tags=["History"])


def _item(r: AnalysisRecord) -> dict:
    return dict(
        id=r.id,
        kind=r.kind,
        field_id=r.field_id,
        filename=r.filename,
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
        AnalysisRecord.filename, AnalysisRecord.score, AnalysisRecord.created_at,
        raiseload=True,
    )).where(AnalysisRecord.client_id == client_id)
    if kind is not None:
        query = query.where(AnalysisRecord.kind == kind)
    rows = db.scalars(query.order_by(AnalysisRecord.id.desc()).limit(MAX_PER_CLIENT)).all()
    ids = [r.id for r in rows if r.kind == "evaluation"]
    plans = db.scalars(select(RoadmapRecord).where(
        RoadmapRecord.client_id == client_id, RoadmapRecord.evaluation_id.in_(ids)
    ).order_by(RoadmapRecord.id.desc())).all() if ids else []
    latest = {}
    for plan in plans:
        latest.setdefault(plan.evaluation_id, plan)
    completions = {}
    if latest:
        for plan_id, task_id in db.execute(select(RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id)
                    .where(RoadmapCompletion.roadmap_id.in_([p.id for p in latest.values()]))):
            completions.setdefault(plan_id, set()).add(task_id)
    stats = {}
    for record_id, record in latest.items():
        plan = read_plan(record.llm_json)
        if plan is None:
            continue
        valid = {f"{key}-{i}" for key in ("foundation", "practice", "interview")
                 for i in range(len(getattr(plan, key).tasks))}
        count = len(valid & completions.get(record.id, set()))
        stats[record_id] = {"days": 90 if isinstance(plan, LegacyRoadmapOutput) else 21,
                            "total": len(valid), "done": count,
                            "percent": round(100 * count / len(valid)) if valid else 0}
    return [{**_item(r), "plan_progress": stats.get(r.id)} for r in rows]


@router.get("/{record_id}", response_model=HistoryDetail)
def get_history(record_id: int, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    r = _get_own(db, client_id, record_id)
    return {**_item(r), "result": json.loads(r.result_json)}


@router.delete("/{record_id}")
def delete_history(record_id: int, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    lock_history_owner(db, client_id)
    r = _get_own(db, client_id, record_id)
    delete_roadmaps(db, client_id, [record_id])
    delete_analysis_cache(db, client_id, [record_id])
    db.delete(r)
    db.commit()
    return {"deleted": record_id}
