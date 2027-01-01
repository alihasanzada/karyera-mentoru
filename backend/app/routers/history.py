import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, load_only

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, RoadmapRecord, RoadmapCompletion, RoadmapWorkspaceRecord
from app.deps import get_client_id
from app.models.schemas import HistoryDetail, HistoryItem, HistoryUpdate, LegacyRoadmapOutput
from app.services.history import MAX_PER_CLIENT, delete_analysis_cache, delete_roadmaps, unlink_deleted_evaluations, lock_history_owner
from app.services.roadmap import read_plan
from app.models.roadmap_workspace import WorkspaceState

router = APIRouter(prefix="/api/history", tags=["History"])


class HistorySelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]] = Field(
        min_length=1, max_length=MAX_PER_CLIENT,
    )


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
    workspaces = {row.roadmap_id: WorkspaceState.model_validate_json(row.state_json)
                  for row in db.scalars(select(RoadmapWorkspaceRecord).where(
                      RoadmapWorkspaceRecord.roadmap_id.in_([p.id for p in latest.values()])))} if latest else {}
    stats = {}
    for record_id, record in latest.items():
        plan = read_plan(record.llm_json)
        if plan is None:
            continue
        valid = {f"{key}-{i}" for key in ("foundation", "practice", "interview")
                 for i in range(len(getattr(plan, key).tasks))}
        workspace = workspaces.get(record.id)
        if workspace and not isinstance(plan, LegacyRoadmapOutput):
            valid.update(key for key, task in workspace.edits.items() if task.custom)
            valid.difference_update(key for key, task in workspace.edits.items() if task.skipped)
        count = len(valid & completions.get(record.id, set()))
        stats[record_id] = {"days": 90 if isinstance(plan, LegacyRoadmapOutput) else 21,
                            "total": len(valid), "done": count,
                            "percent": round(100 * count / len(valid)) if valid else 0}
    return [{**_item(r), "plan_progress": stats.get(r.id)} for r in rows]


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


def _delete_owned(db: Session, client_id: str, ids: list[int], *, evaluations_only: bool = False) -> None:
    lock_history_owner(db, client_id)
    conditions = [AnalysisRecord.client_id == client_id, AnalysisRecord.id.in_(ids)]
    missing_message = "Nəticə tapılmadı."
    if evaluations_only:
        conditions.append(AnalysisRecord.kind == "evaluation")
        missing_message = "Seçilən analizlərdən biri tapılmadı."
    # Lock in the same order as roadmap operations on PostgreSQL.
    owned = db.scalars(select(AnalysisRecord.id).where(*conditions)
                       .order_by(AnalysisRecord.id).with_for_update()).all()
    if len(owned) != len(ids):
        raise HTTPException(404, missing_message)

    delete_roadmaps(db, client_id, ids)
    delete_analysis_cache(db, client_id, ids)
    unlink_deleted_evaluations(db, client_id, ids)
    removed = db.scalars(delete(AnalysisRecord).where(*conditions).returning(AnalysisRecord.id)).all()
    if len(removed) != len(ids):
        db.rollback()
        raise HTTPException(404, missing_message)
    db.commit()


@router.post("/bulk-delete")
def delete_history_selection(data: HistorySelection, client_id: str = Depends(get_client_id),
                             db: Session = Depends(get_db)):
    if len(set(data.ids)) != len(data.ids):
        raise HTTPException(422, "Hər analizi yalnız bir dəfə seç.")
    _delete_owned(db, client_id, data.ids, evaluations_only=True)
    return {"deleted": data.ids}


@router.delete("/{record_id}")
def delete_history(record_id: int, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    _delete_owned(db, client_id, [record_id])
    return {"deleted": record_id}
