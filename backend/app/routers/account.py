import json

from fastapi import APIRouter, Depends
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, ApplicationRecord, MentorMessage, RoadmapCompletion, RoadmapRecord, User
from app.deps import current_user
from app.routers.applications import _out as application_data
from app.routers.history import _item as analysis_metadata
from app.routers.profile import load_profile

router = APIRouter(prefix="/api/account", tags=["Account"])


@router.get("/export")
def export_account(user: User = Depends(current_user), db: Session = Depends(get_db)):
    client_id = f"user-{user.id}"
    analyses = db.scalars(select(AnalysisRecord).where(
        AnalysisRecord.client_id == client_id,
    ).order_by(AnalysisRecord.id)).all()
    roadmaps = db.scalars(select(RoadmapRecord).where(
        RoadmapRecord.client_id == client_id,
    ).order_by(RoadmapRecord.id)).all()
    completions: dict[int, list[str]] = {}
    if roadmaps:
        for roadmap_id, task_id in db.execute(select(
            RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id,
        ).join(RoadmapRecord, RoadmapRecord.id == RoadmapCompletion.roadmap_id).where(
            RoadmapRecord.client_id == client_id,
        ).order_by(RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id)):
            completions.setdefault(roadmap_id, []).append(task_id)
    mentor_messages = db.scalars(select(MentorMessage).where(
        MentorMessage.user_id == user.id,
    ).order_by(MentorMessage.id)).all()
    applications = db.scalars(select(ApplicationRecord).where(
        ApplicationRecord.client_id == client_id,
    ).order_by(ApplicationRecord.id)).all()

    data = {
        "version": 1,
        "account": {"email": user.email, "created_at": user.created_at.isoformat() + "Z"},
        "profile": load_profile(db, user.id).model_dump(mode="json"),
        "analyses": [
            {**analysis_metadata(row), "consent_version": row.consent_version, "result": json.loads(row.result_json)}
            for row in analyses
        ],
        "roadmaps": [
            {"id": row.id, "evaluation_id": row.evaluation_id, "created_at": row.created_at.isoformat() + "Z",
             "plan": json.loads(row.llm_json), "completed_task_ids": completions.get(row.id, [])}
            for row in roadmaps
        ],
        "mentor_conversations": [
            {"question": row.question, "answer": row.answer, "created_at": row.created_at.isoformat() + "Z"}
            for row in mentor_messages
        ],
        "applications": [application_data(row) for row in applications],
    }
    return JSONResponse(jsonable_encoder(data), headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": 'attachment; filename="karyera-mentoru-data.json"',
        "X-Content-Type-Options": "nosniff",
    })
