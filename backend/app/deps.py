from datetime import datetime, timezone
from hashlib import sha256

from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.orm import Session
from app.config import settings

from app.db.database import get_db
from app.db.db_models import LoginSession, User


# Earlier password-only sessions use URL-safe tokens without this prefix.
VERIFIED_SESSION_PREFIX = "otp1."
AUTHENTICATOR_SESSION_PREFIX = "mfa1."


def current_session(session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> LoginSession:
    if not session or (settings.auth_mode == "email-otp" and not session.startswith(VERIFIED_SESSION_PREFIX)):
        raise HTTPException(status_code=401, detail="Hesabına daxil ol.")
    login = db.get(LoginSession, sha256(session.encode()).hexdigest())
    if not login or login.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Sessiya bitib. Yenidən daxil ol.")
    return login


def current_user(login: LoginSession = Depends(current_session), db: Session = Depends(get_db)) -> User:
    user = db.get(User, login.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Hesab tapılmadı.")
    return user


def get_client_id(user: User = Depends(current_user)) -> str:
    return f"user-{user.id}"
