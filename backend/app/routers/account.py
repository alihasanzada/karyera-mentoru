import json
from datetime import datetime, timezone
from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, ApplicationRecord, LoginSession, MentorConversation, MentorMessage, MentorMessageMeta, PrivacyPreferences, RoadmapCompletion, RoadmapRecord, RoadmapWorkspaceRecord, User, UserPreferences
from app.deps import current_session, current_user
from app.routers.applications import _out as application_data
from app.routers.history import _item as analysis_metadata
from app.routers.profile import load_profile
from app.services.login_activity import recent_logins
from app.services.mentor_conversations import serialize_conversation, serialize_turn

router = APIRouter(prefix="/api/account", tags=["Account"])


def _active_sessions(db: Session, user_id: int):
    return db.scalars(select(LoginSession).where(
        LoginSession.user_id == user_id,
        LoginSession.expires_at > datetime.now(timezone.utc).replace(tzinfo=None),
    ).order_by(LoginSession.expires_at.desc(), LoginSession.token_hash))


def _session_id(row: LoginSession) -> str:
    # A public reference to the row cannot be used in place of the login cookie.
    return sha256(("session-list:" + row.token_hash).encode()).hexdigest()


@router.get("/sessions")
def list_sessions(response: Response, login: LoginSession = Depends(current_session),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return [{
        "id": _session_id(row),
        "is_current": row.token_hash == login.token_hash,
        "started_at": row.started_at.isoformat() + "Z" if row.started_at else None,
        "expires_at": row.expires_at.isoformat() + "Z",
        "device_kind": row.device_kind,
    } for row in _active_sessions(db, user.id)]


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, response: Response, login: LoginSession = Depends(current_session),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    if session_id == _session_id(login):
        raise HTTPException(409, "Bu sessiyanı bitirmək üçün hesabdan çıx.")
    target = next((row for row in _active_sessions(db, user.id) if _session_id(row) == session_id), None)
    if target is None:
        raise HTTPException(404, "Sessiya tapılmadı.")
    db.execute(delete(LoginSession).where(
        LoginSession.user_id == user.id, LoginSession.token_hash == target.token_hash,
    ))
    db.commit()
    return {"ok": True}


@router.get("/login-activity")
def list_login_activity(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return recent_logins(db, user.id)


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
    roadmaps_workspace = {}
    if roadmaps:
        roadmaps_workspace = dict(db.execute(select(RoadmapWorkspaceRecord.roadmap_id, RoadmapWorkspaceRecord.state_json)
                                     .where(RoadmapWorkspaceRecord.roadmap_id.in_([plan.id for plan in roadmaps]))).all())
        for roadmap_id, task_id in db.execute(select(
            RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id,
        ).join(RoadmapRecord, RoadmapRecord.id == RoadmapCompletion.roadmap_id).where(
            RoadmapRecord.client_id == client_id,
        ).order_by(RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id)):
            completions.setdefault(roadmap_id, []).append(task_id)
    mentor_messages = db.execute(select(MentorMessage, MentorMessageMeta).outerjoin(
        MentorMessageMeta, MentorMessageMeta.message_id == MentorMessage.id,
    ).where(
        MentorMessage.user_id == user.id,
    ).order_by(MentorMessage.id)).all()
    threads = {item["id"]: {**item, "turns": []}
               for item in map(serialize_conversation, db.scalars(
                   select(MentorConversation).where(MentorConversation.user_id == user.id)
               ))}
    for message, meta in mentor_messages:
        identifier = (meta.conversation_id if meta else None) or 0
        threads.setdefault(identifier, {**serialize_conversation(None), "turns": []})["turns"].append(
            serialize_turn(message, meta),
        )
    applications = db.scalars(select(ApplicationRecord).where(
        ApplicationRecord.client_id == client_id,
        ApplicationRecord.deleted_at.is_(None),
    ).order_by(ApplicationRecord.id)).all()
    preferences = db.get(UserPreferences, user.id)
    privacy = db.get(PrivacyPreferences, user.id)

    data = {
        "version": 1,
        "account": {"email": user.email, "created_at": user.created_at.isoformat() + "Z"},
        "login_activity": recent_logins(db, user.id),
        "profile": load_profile(db, user.id).model_dump(mode="json"),
        "preferences": json.loads(preferences.value_json) if preferences else None,
        "privacy": None if privacy is None else {
            "allow_cv_processing": privacy.allow_cv_processing, "mask_contacts": privacy.mask_contacts,
            "retention_days": privacy.retention_days,
        },
        "analyses": [
            {**analysis_metadata(row), "consent_version": row.consent_version, "result": json.loads(row.result_json)}
            for row in analyses
        ],
        "roadmaps": [
            {"id": row.id, "evaluation_id": row.evaluation_id, "created_at": row.created_at.isoformat() + "Z",
             "plan": json.loads(row.llm_json), "completed_task_ids": completions.get(row.id, []),
             "workspace": json.loads(roadmaps_workspace[row.id]) if row.id in roadmaps_workspace else None}
            for row in roadmaps
        ],
        "mentor_conversations": [
            {"question": row.question, "answer": row.answer, "created_at": row.created_at.isoformat() + "Z"}
            for row, _ in mentor_messages
        ],
        "mentor_threads": list(threads.values()),
        "applications": [application_data(row) for row in applications],
    }
    return JSONResponse(jsonable_encoder(data), headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": 'attachment; filename="karyera-mentoru-data.json"',
        "X-Content-Type-Options": "nosniff",
    })
