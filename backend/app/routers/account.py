import json
from base64 import b64encode
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db.database import get_db
from app.db.db_models import AccountAvatar, AccountEmailChallenge, AnalysisRecord, ApplicationRecord, AuthenticatorFactor, BackupCode, GoogleFlow, GoogleIdentity, LoginActivity, LoginSession, MentorConversation, MentorMessage, MentorMessageMeta, PasskeyCredential, PasskeyFlow, PrivacyPreferences, RoadmapCompletion, RoadmapRecord, RoadmapWorkspaceRecord, User, UserPreferences, UserProfile
from app.deps import current_session, current_user
from app.routers.applications import _out as application_data
from app.routers.auth import EmailInput, SignupData, SignupVerification, _clear_session_cookies, _delete_sessions, _matches, _sqlite_account_id
from app.routers.history import _item as analysis_metadata
from app.routers.profile import load_profile
from app.services import account_email, login_otp
from app.services.avatar import MAX_AVATAR_BYTES, normalize_avatar
from app.services.login_activity import recent_logins
from app.services.mentor_conversations import empty_conversations, serialize_conversation, serialize_turn
from app.services.otp_email import notify_email_change
from app.services.privacy import delete_owned_history, lock_account

router = APIRouter(prefix="/api/account", tags=["Account"])


class CurrentPassword(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=128)


class ChangeEmailRequest(CurrentPassword, EmailInput):
    @field_validator("email")
    @classmethod
    def deliverable(cls, value: str) -> str:
        return SignupData.deliverable_address(value)


class DeleteAccount(CurrentPassword):
    confirm_email: str = Field(max_length=254)


def _locked_session(db: Session, user_id: int, token_hash: str) -> User:
    lock_account(db, user_id)
    login = db.get(LoginSession, token_hash, populate_existing=True)
    if login is None or login.user_id != user_id or login.expires_at <= login_otp._now():
        raise HTTPException(401, "Sessiya bitib. Yenidən daxil ol.")
    return db.get(User, user_id, populate_existing=True)


def _check_password(user: User, password: SecretStr) -> None:
    if not _matches(password.get_secret_value(), user.password_hash):
        raise HTTPException(403, "Cari şifrə yanlışdır.")


@router.post("/email/request", status_code=202)
def request_email_change(data: ChangeEmailRequest, response: Response, login: LoginSession = Depends(current_session),
                         db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    if data.email == user.email or db.scalar(select(User.id).where(User.email == data.email)) is not None:
        raise HTTPException(409, "Bu e-poçt ünvanından istifadə etmək mümkün deyil.")
    purpose = f"change:{user.id}"
    prior = db.scalar(select(AccountEmailChallenge.issued_at).where(
        AccountEmailChallenge.purpose == purpose,
    ).order_by(AccountEmailChallenge.issued_at.desc()).limit(1))
    now = login_otp._now()
    if prior and prior + timedelta(seconds=login_otp.RESEND_WAIT) > now:
        raise login_otp._rate_limited(prior, now)
    db.execute(delete(AccountEmailChallenge).where(AccountEmailChallenge.purpose == purpose))
    account_email.issue(db, purpose, data.email, login.token_hash, {"password_hash": user.password_hash})
    response.headers["Cache-Control"] = "no-store"
    return {"expires_in": login_otp.OTP_AGE, "resend_after": login_otp.RESEND_WAIT}


@router.post("/email/verify")
def confirm_email_change(data: SignupVerification, response: Response, tasks: BackgroundTasks,
                         login: LoginSession = Depends(current_session), db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    stored = account_email.consume(db, f"change:{user.id}", data.email, login.token_hash, data.code.get_secret_value())
    if stored["password_hash"] != user.password_hash:
        raise HTTPException(409, "Şifrə dəyişib. Sorğunu yenidən başlat.")
    old_email = user.email
    user.email = data.email
    try:
        _delete_sessions(db, user.id)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "Bu e-poçt ünvanından istifadə etmək mümkün deyil.") from error
    tasks.add_task(notify_email_change, old_email)
    _clear_session_cookies(response)
    return {"ok": True}


@router.delete("")
def delete_account(data: DeleteAccount, response: Response, login: LoginSession = Depends(current_session),
                   db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    if data.confirm_email.strip().lower() != user.email:
        raise HTTPException(422, "Təsdiq üçün hesabının e-poçt ünvanını yaz.")
    user_id = user.id
    client_id = f"user-{user_id}"
    ids = list(db.scalars(select(AnalysisRecord.id).where(AnalysisRecord.client_id == client_id)))
    delete_owned_history(db, client_id, ids)
    empty_conversations(db, user_id)
    db.execute(delete(ApplicationRecord).where(ApplicationRecord.client_id == client_id))
    for model in (AccountAvatar, BackupCode, AuthenticatorFactor, GoogleIdentity, GoogleFlow, PasskeyCredential,
                  PasskeyFlow, LoginActivity, PrivacyPreferences, UserPreferences, UserProfile):
        db.execute(delete(model).where(model.user_id == user_id))
    _delete_sessions(db, user_id)
    _sqlite_account_id(db, reserve=user_id)
    db.delete(user)
    db.commit()
    _clear_session_cookies(response)
    return {"ok": True}


@router.get("/avatar")
def show_avatar(user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.get(AccountAvatar, user.id)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if row is None:
        return Response(status_code=204, headers=headers)
    return Response(row.image, media_type="image/jpeg", headers=headers)


@router.put("/avatar")
async def save_avatar(response: Response, file: UploadFile = File(...), user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    user_id = user.id
    db.rollback()
    content = await file.read(MAX_AVATAR_BYTES + 1)
    if len(content) > MAX_AVATAR_BYTES:
        raise HTTPException(413, "Profil şəkli maksimum 2 MB ola bilər.")
    try:
        image = await run_in_threadpool(normalize_avatar, content)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    lock_account(db, user_id)
    row = db.get(AccountAvatar, user_id)
    if row is None:
        db.add(AccountAvatar(user_id=user_id, image=image))
    else:
        row.image = image
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return {"ok": True}


@router.delete("/avatar")
def delete_avatar(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    db.execute(delete(AccountAvatar).where(AccountAvatar.user_id == user.id))
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return {"ok": True}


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
    avatar = db.get(AccountAvatar, user.id)

    data = {
        "version": 1,
        "account": {"email": user.email, "created_at": user.created_at.isoformat() + "Z"},
        "login_activity": recent_logins(db, user.id),
        "avatar": {"media_type": "image/jpeg", "base64": b64encode(avatar.image).decode("ascii")} if avatar else None,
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
