from pydantic import BaseModel
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.db.db_models import AnalysisRecord, ApplicationRecord, EvaluationCache, MentorConversation, RoadmapCompletion, RoadmapRecord, RoadmapWorkspaceRecord, ScoreShare, User

MAX_PER_CLIENT = 50


def unlink_deleted_evaluations(db: Session, client_id: str, ids: list[int]) -> None:
    db.execute(update(ApplicationRecord).where(
        ApplicationRecord.client_id == client_id, ApplicationRecord.evaluation_id.in_(ids),
    ).values(evaluation_id=None))
    if client_id.startswith("user-"):
        db.execute(update(MentorConversation).where(
            MentorConversation.user_id == int(client_id.removeprefix("user-")),
            MentorConversation.evaluation_id.in_(ids),
        ).values(evaluation_id=None, context_mode="none", revision=MentorConversation.revision + 1))


def delete_roadmaps(db: Session, client_id: str, evaluation_ids: list[int]) -> None:
    if db.get_bind().dialect.name == "postgresql":
        # Roadmap creation and task updates lock the same evaluation rows.
        db.execute(select(AnalysisRecord.id).where(
            AnalysisRecord.client_id == client_id, AnalysisRecord.id.in_(evaluation_ids),
        ).order_by(AnalysisRecord.id).with_for_update()).all()
    db.execute(delete(ScoreShare).where(ScoreShare.analysis_id.in_(
        select(AnalysisRecord.id).where(AnalysisRecord.client_id == client_id, AnalysisRecord.id.in_(evaluation_ids)))))
    plans = select(RoadmapRecord.id).where(
        RoadmapRecord.client_id == client_id, RoadmapRecord.evaluation_id.in_(evaluation_ids),
    )
    db.execute(delete(RoadmapCompletion).where(RoadmapCompletion.roadmap_id.in_(plans)))
    db.execute(delete(RoadmapWorkspaceRecord).where(RoadmapWorkspaceRecord.roadmap_id.in_(plans)))
    db.execute(delete(RoadmapRecord).where(RoadmapRecord.id.in_(plans)))


def delete_analysis_cache(db: Session, client_id: str, ids: list[int]) -> None:
    keys = select(AnalysisRecord.cache_key).where(
        AnalysisRecord.client_id == client_id, AnalysisRecord.id.in_(ids),
        AnalysisRecord.cache_key.is_not(None),
    )
    db.execute(delete(EvaluationCache).where(EvaluationCache.key.in_(keys)))


def lock_history_owner(db: Session, client_id: str) -> None:
    if db.get_bind().dialect.name == "postgresql":
        user_id = int(client_id.removeprefix("user-"))
        db.execute(select(User.id).where(User.id == user_id).with_for_update()).scalar_one()


def save_record(
    db: Session,
    client_id: str,
    kind: str,
    filename: str,
    result: BaseModel,
    field_id: str | None = None,
    score: int | None = None,
    cache_key: str | None = None,
    consent_version: str | None = None,
) -> int:
    lock_history_owner(db, client_id)
    record = AnalysisRecord(
        client_id=client_id,
        kind=kind,
        field_id=field_id,
        filename=filename,
        score=score,
        cache_key=cache_key,
        consent_version=consent_version,
        result_json=result.model_dump_json(),
    )
    db.add(record)
    db.flush()
    record_id = record.id

    # Keep only the last 50 results for each user
    old_ids = db.scalars(
        select(AnalysisRecord.id)
        .where(AnalysisRecord.client_id == client_id)
        .order_by(AnalysisRecord.id.desc())
        .offset(MAX_PER_CLIENT)
    ).all()
    if old_ids:
        delete_roadmaps(db, client_id, old_ids)
        delete_analysis_cache(db, client_id, old_ids)
        unlink_deleted_evaluations(db, client_id, old_ids)
        db.execute(delete(AnalysisRecord).where(AnalysisRecord.id.in_(old_ids)))
    db.commit()
    return record_id
