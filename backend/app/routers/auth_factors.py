from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AuthenticatorFactor, AuthenticatorTicket, BackupCode, LoginSession, User
from app.deps import current_session, current_user
from app.routers.account import CurrentPassword, _check_password, _locked_session
from app.routers.auth import _login
from app.services import authenticator, login_otp
from app.services.privacy import lock_account

router = APIRouter(prefix="/api/auth/authenticator", tags=["Authenticator"])


class CodeAndPassword(CurrentPassword):
    code: SecretStr = Field(min_length=6, max_length=6)


class FactorCode(BaseModel):
    code: SecretStr = Field(min_length=6, max_length=48)


@router.get("/settings")
def factor_settings(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        authenticator._box()
        configured = True
    except HTTPException:
        configured = False
    row = db.get(AuthenticatorFactor, user.id)
    remaining = db.scalar(select(func.count()).select_from(BackupCode).where(BackupCode.user_id == user.id))
    response.headers["Cache-Control"] = "no-store"
    return {"configured": configured, "enabled": bool(row and row.enabled), "backup_codes_remaining": remaining}


@router.post("/setup")
def setup_factor(data: CurrentPassword, response: Response, login: LoginSession = Depends(current_session),
                 db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    row = db.get(AuthenticatorFactor, user.id)
    if row and row.enabled:
        raise HTTPException(409, "Autentifikator artıq aktivdir.")
    secret, encrypted = authenticator.new_seed()
    if row is None:
        row = AuthenticatorFactor(user_id=user.id, enabled=False, last_step=-1)
        db.add(row)
    row.encrypted_seed = encrypted
    row.setup_expires_at = login_otp._now() + timedelta(minutes=10)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"manual_key": secret}


def _authenticated_factor(data: CodeAndPassword, login: LoginSession, db: Session, *, pending: bool = False):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    row = db.get(AuthenticatorFactor, user.id)
    if not row or row.enabled == pending or (pending and row.setup_expires_at <= login_otp._now()):
        raise HTTPException(409, "Autentifikator ayarlarını yenidən aç.")
    if not authenticator.verify_code(row, data.code.get_secret_value().strip()):
        raise HTTPException(400, "Autentifikator kodu yanlışdır və ya istifadə edilib.")
    return row


@router.post("/enable")
def enable_factor(data: CodeAndPassword, response: Response, login: LoginSession = Depends(current_session),
                  db: Session = Depends(get_db)):
    row = _authenticated_factor(data, login, db, pending=True)
    row.enabled = True
    codes = authenticator.replace_backup_codes(db, row.user_id)
    db.execute(delete(LoginSession).where(LoginSession.user_id == row.user_id, LoginSession.token_hash != login.token_hash))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"backup_codes": codes}


@router.post("/backup-codes")
def rotate_backup_codes(data: CodeAndPassword, response: Response, login: LoginSession = Depends(current_session),
                        db: Session = Depends(get_db)):
    row = _authenticated_factor(data, login, db)
    codes = authenticator.replace_backup_codes(db, row.user_id)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"backup_codes": codes}


@router.delete("/settings")
def disable_factor(data: CodeAndPassword, response: Response, login: LoginSession = Depends(current_session),
                   db: Session = Depends(get_db)):
    row = _authenticated_factor(data, login, db)
    db.execute(delete(BackupCode).where(BackupCode.user_id == row.user_id))
    db.execute(delete(AuthenticatorTicket).where(AuthenticatorTicket.user_id == row.user_id))
    db.delete(row)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}


@router.get("/pending")
def pending_factor(request: Request, response: Response, db: Session = Depends(get_db)):
    row = authenticator.ticket(db, request)
    response.headers["Cache-Control"] = "no-store"
    return {"expires_in": max(1, int((row.expires_at - login_otp._now()).total_seconds()))}


@router.post("/verify")
def verify_factor(data: FactorCode, request: Request, response: Response, db: Session = Depends(get_db)):
    snapshot = authenticator.ticket(db, request)
    user_id = snapshot.user_id
    lock_account(db, user_id)
    row = authenticator.ticket(db, request, refresh=True)
    factor = db.get(AuthenticatorFactor, user_id, populate_existing=True)
    if factor is None or not factor.enabled:
        raise HTTPException(410, "Təsdiqin vaxtı bitib. Yenidən daxil ol.")
    code = data.code.get_secret_value().strip()
    authenticator_verified = authenticator.verify_code(factor, code)
    if not authenticator_verified and not authenticator.use_backup_code(db, user_id, code):
        row.attempts_left -= 1
        db.commit()
        raise HTTPException(400, "Autentifikator və ya ehtiyat kodu yanlışdır.")
    email_verified = row.email_verified
    db.delete(row)
    response.delete_cookie(authenticator.COOKIE, path="/api/auth")
    return _login(response, request, db, db.get(User, user_id), otp_verified=email_verified,
                  authenticator_verified=authenticator_verified)
