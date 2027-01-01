import json
import secrets
from datetime import timedelta
from hashlib import sha256
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
try:
    from webauthn import (generate_authentication_options, generate_registration_options, options_to_json,
                          verify_authentication_response, verify_registration_response)
    from webauthn.helpers import bytes_to_base64url, parse_authentication_credential_json
    from webauthn.helpers.exceptions import WebAuthnException
    from webauthn.helpers.structs import AuthenticatorSelectionCriteria, ResidentKeyRequirement, UserVerificationRequirement
except ImportError:
    WEBAUTHN_AVAILABLE = False
else:
    WEBAUTHN_AVAILABLE = True

from app.config import settings
from app.db.database import SessionLocal, get_db
from app.db.db_models import LoginSession, PasskeyCredential, PasskeyFlow, User
from app.deps import current_session
from app.routers.account import CurrentPassword, _check_password, _locked_session
from app.routers.auth import _challenge_response, _finish_primary
from app.services import login_otp
from app.services.privacy import lock_account

router = APIRouter(prefix="/api/auth/passkeys", tags=["Passkeys"])
PATH = "/api/auth/passkeys"
COOKIE = "passkey_flow"
FLOW_SECONDS = 180
DEVICE_LIMIT = 10


class RegisterPasskey(CurrentPassword):
    label: str = Field(min_length=1, max_length=80)


class CredentialBody(BaseModel):
    credential: dict


def _origin(request: Request) -> tuple[str, str]:
    configured = settings.passkey_origin
    value = urlsplit(configured)
    local = not settings.render and value.hostname in {"localhost", "127.0.0.1"}
    if (not WEBAUTHN_AVAILABLE or not configured or value.netloc != request.url.netloc or not value.hostname
            or value.path or value.query or value.fragment or value.username
            or value.scheme not in ({"https", "http"} if local else {"https"})):
        raise HTTPException(404, "Giriş açarları hazırda aktiv deyil.")
    return configured, value.hostname


@router.get("/status")
def passkey_status(request: Request):
    try:
        _origin(request)
    except HTTPException:
        return {"enabled": False}
    return {"enabled": True}


def _start(request: Request, response: Response, db: Session, kind: str, challenge: bytes, **fields) -> None:
    previous = request.cookies.get(COOKIE, "")
    if len(previous) == 43:
        db.execute(delete(PasskeyFlow).where(PasskeyFlow.token_hash == sha256(previous.encode()).hexdigest()))
    token = secrets.token_urlsafe(32)
    db.add(PasskeyFlow(token_hash=sha256(token.encode()).hexdigest(), kind=kind, challenge=challenge,
                       expires_at=login_otp._now() + timedelta(seconds=FLOW_SECONDS), **fields))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=FLOW_SECONDS, httponly=True,
                        secure=settings.render or request.url.scheme == "https", samesite="strict", path=PATH)
    response.headers["Cache-Control"] = "no-store"


def _consume(request: Request, response: Response, db: Session, kind: str):
    token = request.cookies.get(COOKIE, "")
    if len(token) != 43:
        raise HTTPException(400, "Giriş açarı sorğusunu yenidən başlat.")
    value = db.execute(delete(PasskeyFlow).where(
        PasskeyFlow.token_hash == sha256(token.encode()).hexdigest(), PasskeyFlow.kind == kind,
        PasskeyFlow.expires_at > login_otp._now(),
    ).returning(PasskeyFlow.challenge, PasskeyFlow.user_id, PasskeyFlow.login_hash,
                 PasskeyFlow.user_handle, PasskeyFlow.label)).one_or_none()
    db.commit()
    if value is None:
        raise HTTPException(400, "Giriş açarı sorğusunu yenidən başlat.")
    response.delete_cookie(COOKIE, path=PATH)
    response.headers["Cache-Control"] = "no-store"
    return value


@router.get("")
def list_passkeys(request: Request, response: Response, login: LoginSession = Depends(current_session),
                  db: Session = Depends(get_db)):
    _, rp_id = _origin(request)
    rows = db.scalars(select(PasskeyCredential).where(
        PasskeyCredential.user_id == login.user_id, PasskeyCredential.rp_id == rp_id,
    ).order_by(PasskeyCredential.created_at.desc())).all()
    response.headers["Cache-Control"] = "no-store"
    return [{"id": row.credential_id, "label": row.label, "created_at": row.created_at.isoformat() + "Z"} for row in rows]


@router.post("/register/options")
def begin_passkey(data: RegisterPasskey, request: Request, response: Response, login: LoginSession = Depends(current_session),
                  db: Session = Depends(get_db)):
    _, rp_id = _origin(request)
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    known = db.scalars(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id)).all()
    if len(known) >= DEVICE_LIMIT:
        raise HTTPException(422, "Ən çox 10 giriş açarı əlavə etmək olar.")
    handle = known[0].user_handle if known else secrets.token_bytes(32)
    options = generate_registration_options(
        rp_id=rp_id, rp_name="Karyera Mentoru", user_name=user.email, user_id=handle,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED, user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    _start(request, response, db, "register", options.challenge, user_id=user.id, login_hash=login.token_hash,
           user_handle=handle, label=data.label.strip() or "Giriş açarı")
    return json.loads(options_to_json(options))


@router.post("/register/verify", status_code=201)
def register_passkey(payload: CredentialBody, request: Request, response: Response,
                     login: LoginSession = Depends(current_session), db: Session = Depends(get_db)):
    origin, rp_id = _origin(request)
    user_id, login_hash = login.user_id, login.token_hash
    flow = _consume(request, response, db, "register")
    if flow.user_id != user_id or flow.login_hash != login_hash:
        raise HTTPException(403, "Giriş açarı başqa sessiyaya aiddir.")
    try:
        result = verify_registration_response(
            credential=payload.credential, expected_challenge=flow.challenge, expected_rp_id=rp_id,
            expected_origin=origin, require_user_verification=True,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as error:
        raise HTTPException(400, "Giriş açarını təsdiqləmək mümkün olmadı.") from error
    _locked_session(db, user_id, login_hash)
    key_id = bytes_to_base64url(result.credential_id)
    if len(key_id) > 1500:
        raise HTTPException(400, "Giriş açarını təsdiqləmək mümkün olmadı.")
    if len(db.scalars(select(PasskeyCredential.credential_id).where(PasskeyCredential.user_id == user_id)).all()) >= DEVICE_LIMIT:
        raise HTTPException(422, "Ən çox 10 giriş açarı əlavə etmək olar.")
    db.add(PasskeyCredential(credential_id=key_id, user_id=user_id, rp_id=rp_id, user_handle=flow.user_handle,
                             public_key=result.credential_public_key, sign_count=result.sign_count, label=flow.label))
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "Bu giriş açarı artıq qeydiyyatdadır.") from error
    return {"ok": True}


@router.post("/login/options")
def begin_passkey_login(request: Request, response: Response, db: Session = Depends(get_db)):
    _, rp_id = _origin(request)
    options = generate_authentication_options(rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED)
    _start(request, response, db, "login", options.challenge)
    return json.loads(options_to_json(options))


@router.post("/login/verify")
def verify_passkey_login(payload: CredentialBody, request: Request, response: Response, db: Session = Depends(get_db)):
    origin, rp_id = _origin(request)
    flow = _consume(request, response, db, "login")
    denied = HTTPException(401, "Giriş açarını təsdiqləmək mümkün olmadı.")
    try:
        credential = parse_authentication_credential_json(payload.credential)
        if len(credential.id) > 1500:
            raise denied
        record = db.get(PasskeyCredential, credential.id)
        if record is None or record.rp_id != rp_id or credential.response.user_handle != record.user_handle:
            raise denied
        user_id = record.user_id
        lock_account(db, user_id)
        record = db.get(PasskeyCredential, credential.id, populate_existing=True)
        if record is None or record.user_id != user_id:
            raise denied
        result = verify_authentication_response(
            credential=credential, expected_challenge=flow.challenge, expected_rp_id=rp_id, expected_origin=origin,
            credential_public_key=record.public_key, credential_current_sign_count=record.sign_count,
            require_user_verification=True,
        )
    except (WebAuthnException, ValueError, TypeError, KeyError) as error:
        raise denied from error
    record.sign_count = result.new_sign_count
    user = db.get(User, user_id)
    if settings.auth_mode == "email-otp":
        token = login_otp.issue(db, user)
        response.status_code = 202
        return _challenge_response(response, request, token)
    return _finish_primary(response, request, db, user)


@router.delete("/{credential_id}")
def remove_passkey(credential_id: str, data: CurrentPassword, request: Request,
                   login: LoginSession = Depends(current_session), db: Session = Depends(get_db)):
    _, rp_id = _origin(request)
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    result = db.execute(delete(PasskeyCredential).where(PasskeyCredential.credential_id == credential_id,
                                                       PasskeyCredential.user_id == user.id, PasskeyCredential.rp_id == rp_id))
    if not result.rowcount:
        raise HTTPException(404, "Giriş açarı tapılmadı.")
    db.commit()
    return {"ok": True}


def purge_passkey_flows() -> None:
    with SessionLocal.begin() as db:
        db.execute(delete(PasskeyFlow).where(PasskeyFlow.expires_at <= login_otp._now()))
