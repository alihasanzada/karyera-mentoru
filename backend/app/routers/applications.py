from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, insert, literal, select, update
from sqlalchemy.orm import Session

from app.db.database import SessionLocal, get_db
from app.db.db_models import AnalysisRecord, ApplicationRecord, User
from app.deps import current_user, get_client_id
from app.models.schemas import (
    ApplicationCreate,
    ApplicationOut,
    ApplicationStatus,
    ApplicationUpdate,
)

router = APIRouter(prefix="/api/applications", tags=["Applications"])

MAX_PER_CLIENT = 200
UNDO_SECONDS = 15


def purge_expired_trash() -> None:
    deadline = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=UNDO_SECONDS)
    with SessionLocal.begin() as db:
        db.execute(delete(ApplicationRecord).where(ApplicationRecord.deleted_at <= deadline))


def _out(r: ApplicationRecord) -> dict:
    return dict(
        id=r.id,
        company=r.company,
        position=r.position,
        status=r.status,
        applied_date=r.applied_date,
        notes=r.notes,
        next_step=r.next_step,
        next_step_date=r.next_step_date,
        archived=r.archived_at is not None,
        evaluation_id=r.evaluation_id,
        interview_feedback=r.interview_feedback or "",
        created_at=r.created_at.isoformat() + "Z",  # UTC
        updated_at=r.updated_at.isoformat() + "Z",
    )


def _get_own(db: Session, client_id: str, application_id: int) -> ApplicationRecord:
    record = db.scalar(
        select(ApplicationRecord).where(
            ApplicationRecord.id == application_id,
            ApplicationRecord.client_id == client_id,
            ApplicationRecord.deleted_at.is_(None),
        )
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Müraciət tapılmadı.")
    return record


def _lock_linked_evaluation(db: Session, client_id: str, evaluation_id: int | None) -> None:
    if evaluation_id is None:
        return
    owned = (
        AnalysisRecord.id == evaluation_id,
        AnalysisRecord.client_id == client_id,
        AnalysisRecord.kind == "evaluation",
    )
    if db.get_bind().dialect.name == "sqlite":
        valid = db.scalar(update(AnalysisRecord).where(*owned).values(id=AnalysisRecord.id).returning(AnalysisRecord.id))
    else:
        valid = db.scalar(select(AnalysisRecord.id).where(*owned).with_for_update())
    if valid is None:
        raise HTTPException(404, "Qiymətləndirmə tapılmadı.")


@router.get("", response_model=list[ApplicationOut])
def list_applications(
    status: ApplicationStatus | None = Query(None, description="Filter by status"),
    include_archived: bool = Query(False, description="Include archived applications"),
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    query = select(ApplicationRecord).where(
        ApplicationRecord.client_id == client_id, ApplicationRecord.deleted_at.is_(None),
    )
    if status:
        query = query.where(ApplicationRecord.status == status)
    if not include_archived:
        query = query.where(ApplicationRecord.archived_at.is_(None))
    rows = db.scalars(query.order_by(ApplicationRecord.id.desc()).limit(MAX_PER_CLIENT)).all()
    return [_out(r) for r in rows]


@router.post("", response_model=ApplicationOut, status_code=201)
def create_application(
    payload: ApplicationCreate,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    client_id = f"user-{user.id}"
    if db.get_bind().dialect.name == "postgresql":
        # Concurrent inserts must count after acquiring the account's row lock.
        db.execute(select(User.id).where(User.id == user.id).with_for_update()).scalar_one()
    db.execute(delete(ApplicationRecord).where(
        ApplicationRecord.client_id == client_id,
        ApplicationRecord.deleted_at <= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=UNDO_SECONDS),
    ))
    count = (
        select(func.count())
        .select_from(ApplicationRecord)
        .where(ApplicationRecord.client_id == client_id)
        .scalar_subquery()
    )
    data = {"client_id": client_id, **payload.model_dump()}
    _lock_linked_evaluation(db, client_id, payload.evaluation_id)
    if data["applied_date"] is None:
        data["applied_date"] = datetime.now(timezone.utc).date()

    # Keep the cap check and insert in one statement for SQLite's single writer.
    table = ApplicationRecord.__table__
    values = select(*(literal(value, table.c[key].type) for key, value in data.items()))
    statement = insert(ApplicationRecord).from_select(list(data), values.where(count < MAX_PER_CLIENT))
    record = db.scalar(statement.returning(ApplicationRecord))
    if record is None:
        raise HTTPException(
            status_code=400,
            detail=f"Maksimum müraciət sayına çatdın ({MAX_PER_CLIENT}). Köhnələrini sil.",
        )

    result = _out(record)
    db.commit()
    return result


@router.patch("/{application_id}", response_model=ApplicationOut)
def update_application(
    application_id: int,
    payload: ApplicationUpdate,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    record = _get_own(db, client_id, application_id)
    changes = payload.model_dump(exclude_unset=True)
    if "evaluation_id" in changes:
        _lock_linked_evaluation(db, client_id, changes["evaluation_id"])
    archived = changes.pop("archived", None)
    if archived is not None and archived != (record.archived_at is not None):
        record.archived_at = datetime.now(timezone.utc).replace(tzinfo=None) if archived else None
    for field, value in changes.items():
        setattr(record, field, value)
    db.commit()
    db.refresh(record)
    return _out(record)


@router.delete("/{application_id}")
def delete_application(
    application_id: int,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    record = _get_own(db, client_id, application_id)
    db.delete(record)
    db.commit()
    return {"deleted": application_id}


@router.post("/{application_id}/trash")
def trash_application(application_id: int, client_id: str = Depends(get_client_id),
                      db: Session = Depends(get_db)):
    removed = db.scalar(update(ApplicationRecord).where(
        ApplicationRecord.id == application_id, ApplicationRecord.client_id == client_id,
        ApplicationRecord.deleted_at.is_(None),
    ).values(deleted_at=datetime.now(timezone.utc).replace(tzinfo=None)).returning(ApplicationRecord.id))
    if removed is None:
        raise HTTPException(404, "Müraciət tapılmadı.")
    db.commit()
    return {"deleted": removed, "undo_seconds": UNDO_SECONDS}


@router.post("/{application_id}/undo-delete", response_model=ApplicationOut)
def undo_application_deletion(application_id: int, client_id: str = Depends(get_client_id),
                              db: Session = Depends(get_db)):
    deadline = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=UNDO_SECONDS)
    record = db.scalar(update(ApplicationRecord).where(
        ApplicationRecord.id == application_id, ApplicationRecord.client_id == client_id,
        ApplicationRecord.deleted_at > deadline,
    ).values(deleted_at=None).returning(ApplicationRecord))
    if record is None:
        raise HTTPException(404, "Müraciəti geri qaytarmaq mümkün olmadı.")
    result = _out(record)
    db.commit()
    return result
