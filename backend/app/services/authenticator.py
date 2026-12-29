import hmac
import secrets
from datetime import timedelta
from hashlib import sha256
from time import time

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, Request, Response
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import SessionLocal
from app.db.db_models import AuthenticatorFactor, AuthenticatorTicket, BackupCode
from app.services.login_otp import MAX_ATTEMPTS, OTP_AGE, _now

try:
    import pyotp
except ImportError:
    pyotp = None

COOKIE = "authenticator_ticket"


def _box() -> Fernet:
    if pyotp is None:
        raise HTTPException(503, "Autentifikator hazırda aktiv deyil.")
    try:
        return Fernet(settings.authenticator_key.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeError) as error:
        raise HTTPException(503, "Autentifikator hazırda aktiv deyil.") from error


def new_seed() -> tuple[str, bytes]:
    box = _box()
    seed = pyotp.random_base32()
    return seed, box.encrypt(seed.encode())


def verify_code(factor: AuthenticatorFactor, code: str) -> bool:
    if len(code) != 6 or not code.isascii() or not code.isdigit():
        return False
    try:
        seed = _box().decrypt(factor.encrypted_seed).decode()
    except InvalidToken as error:
        raise HTTPException(503, "Autentifikator hazırda aktiv deyil.") from error
    generator = pyotp.TOTP(seed)
    current = int(time()) // generator.interval
    for step in (current, current - 1, current + 1):
        if step > factor.last_step and hmac.compare_digest(generator.generate_otp(step), code):
            factor.last_step = step
            return True
    return False


def _backup_digest(code: str) -> str:
    return sha256(code.replace("-", "").lower().encode()).hexdigest()


def replace_backup_codes(db: Session, user_id: int) -> list[str]:
    db.execute(delete(BackupCode).where(BackupCode.user_id == user_id))
    codes = []
    for _ in range(8):
        value = secrets.token_hex(12)
        code = "-".join(value[i:i + 6] for i in range(0, len(value), 6))
        codes.append(code)
        db.add(BackupCode(user_id=user_id, digest=_backup_digest(code)))
    return codes


def use_backup_code(db: Session, user_id: int, code: str) -> bool:
    return db.execute(delete(BackupCode).where(
        BackupCode.user_id == user_id, BackupCode.digest == _backup_digest(code),
    )).rowcount == 1


def start_ticket(response: Response, request: Request, db: Session, user_id: int, email_verified: bool):
    token = secrets.token_urlsafe(32)
    db.execute(delete(AuthenticatorTicket).where(AuthenticatorTicket.user_id == user_id))
    db.add(AuthenticatorTicket(token_hash=sha256(token.encode()).hexdigest(), user_id=user_id,
                               email_verified=email_verified, expires_at=_now() + timedelta(seconds=OTP_AGE),
                               attempts_left=MAX_ATTEMPTS))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=OTP_AGE, httponly=True,
                        secure=settings.render or request.url.scheme == "https", samesite="strict", path="/api/auth")
    response.status_code = 202
    response.headers["Cache-Control"] = "no-store"
    return {"authenticator_required": True, "expires_in": OTP_AGE}


def ticket(db: Session, request: Request, *, refresh: bool = False) -> AuthenticatorTicket:
    token = request.cookies.get(COOKIE, "")
    row = db.get(AuthenticatorTicket, sha256(token.encode()).hexdigest(),
                 populate_existing=refresh) if len(token) == 43 else None
    if not row or row.attempts_left <= 0 or row.expires_at <= _now():
        raise HTTPException(410, "Təsdiqin vaxtı bitib. Yenidən daxil ol.")
    return row


def purge_expired() -> None:
    with SessionLocal.begin() as db:
        db.execute(delete(AuthenticatorTicket).where(AuthenticatorTicket.expires_at <= _now()))
        db.execute(delete(AuthenticatorFactor).where(
            AuthenticatorFactor.enabled.is_(False), AuthenticatorFactor.setup_expires_at <= _now(),
        ))
