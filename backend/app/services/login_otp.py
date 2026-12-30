from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from math import ceil
import re
import secrets

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import SessionLocal, upsert
from app.db.db_models import LoginChallenge, LoginSession, ResetChallenge, User
from app.services.otp_email import EmailDeliveryError, send_login_code, send_reset_code
from app.services.privacy import lock_account

OTP_COOKIE = "login_challenge"
RESET_COOKIE = "reset_challenge"
OTP_AGE = 300
RESEND_WAIT = 60
MAX_ATTEMPTS = 5


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _secret() -> bytes:
    key = settings.otp_secret.get_secret_value().encode("utf-8")
    if len(key) < 32:
        raise HTTPException(503, "E-poçtla təsdiqləmə hazırda əlçatan deyil.")
    return key


def _mac(key: bytes, token_hash: str, code: str) -> str:
    return hmac.new(key, f"{token_hash}:{code}".encode(), sha256).hexdigest()


def _expired() -> HTTPException:
    return HTTPException(410, "Kod artıq qüvvədə deyil. Şifrə ilə yenidən daxil ol.")


def _rate_limited(issued_at: datetime, now: datetime) -> HTTPException:
    retry = max(1, ceil((issued_at + timedelta(seconds=RESEND_WAIT) - now).total_seconds()))
    return HTTPException(429, "Yeni kod üçün bir az gözlə.", headers={"Retry-After": str(retry)})


def _token_hash(token: str | None) -> str | None:
    if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return sha256(token.encode()).hexdigest()
    return None


def _active(token_hash: str, now: datetime, model=LoginChallenge):
    return (
        model.token_hash == token_hash,
        model.delivered.is_(True),
        model.expires_at > now,
        model.attempts_left > 0,
    )


def _new_code(key: bytes, now: datetime, previous: LoginChallenge | ResetChallenge | None, token: str) -> tuple[str, dict]:
    token_hash = sha256(token.encode()).hexdigest()
    code = f"{secrets.randbelow(1_000_000):06d}"
    while previous and hmac.compare_digest(_mac(key, previous.token_hash, code), previous.code_mac):
        code = f"{secrets.randbelow(1_000_000):06d}"
    return code, {
        "token_hash": token_hash,
        "code_mac": _mac(key, token_hash, code),
        "issued_at": now,
        "expires_at": now + timedelta(seconds=OTP_AGE),
        "attempts_left": MAX_ATTEMPTS,
        "delivered": False,
    }


def recovery_token(browser: str | None, email: str) -> str:
    # A repeat request during cooldown must not strand the already delivered code.
    # Bind each account to a distinct challenge even in the same browser.
    if not _token_hash(browser):
        raise HTTPException(400, "Bərpa sorğusunu bu brauzerdə yenidən başlat.")
    return hmac.new(_secret(), f"reset:{browser}:{email}".encode(), sha256).hexdigest()[:43]


def deliver_reset(bind, email: str, token: str) -> None:
    # Run lookup and delivery after the same response for all addresses.
    with Session(bind) as db:
        user = db.scalar(select(User).where(User.email == email))
        if user:
            try:
                lock_account(db, user.id)
                db.refresh(user)
                if user.email == email:
                    issue(db, user, reset_token=token)
            except HTTPException:
                # Cooldown, superseded request or delivery failure. Never log codes.
                db.rollback()


def issue(db: Session, user: User, previous: LoginChallenge | None = None, *, reset_token: str | None = None) -> str:
    model = ResetChallenge if reset_token else LoginChallenge
    token = reset_token or secrets.token_urlsafe(32)
    key = _secret()
    now = _now()
    user_id, email = user.id, user.email
    if previous and previous.issued_at + timedelta(seconds=RESEND_WAIT) > now:
        raise _rate_limited(previous.issued_at, now)
    prior = db.get(ResetChallenge, user_id) if reset_token else previous
    code, values = _new_code(key, now, prior, token)
    if previous:
        statement = update(LoginChallenge).where(
            *_active(previous.token_hash, now),
            LoginChallenge.issued_at <= now - timedelta(seconds=RESEND_WAIT),
        ).values(**values)
    else:
        statement = upsert(db.get_bind(), model).values(user_id=user_id, **values).on_conflict_do_update(
            index_elements=[model.user_id], set_=values,
            where=model.issued_at <= now - timedelta(seconds=RESEND_WAIT),
        )
    if not db.execute(statement).rowcount:
        db.rollback()
        if previous:
            raise _expired()
        last_issued = db.scalar(select(model.issued_at).where(model.user_id == user_id))
        raise _rate_limited(last_issued or now, now)
    db.commit()

    # Release database locks before contacting the email provider.
    reservation = (
        model.user_id == user_id,
        model.token_hash == values["token_hash"],
        model.code_mac == values["code_mac"],
    )
    try:
        if reset_token:
            send_reset_code(email, code)
        else:
            send_login_code(email, code)
    except EmailDeliveryError:
        db.execute(update(model).where(*reservation).values(code_mac="", attempts_left=0))
        db.commit()
        raise HTTPException(503, "Giriş kodunu göndərmək alınmadı. Bir az sonra yenidən cəhd et.") from None

    sent_at = _now()
    activated = db.execute(update(model).where(*reservation).values(
        delivered=True, issued_at=sent_at, expires_at=sent_at + timedelta(seconds=OTP_AGE),
    ))
    db.commit()
    if not activated.rowcount:
        raise _expired()
    return token


def _find_active(db: Session, token: str | None, now: datetime) -> LoginChallenge:
    digest = _token_hash(token)
    challenge = db.scalar(select(LoginChallenge).where(*_active(digest, now))) if digest else None
    if not challenge:
        raise _expired()
    return challenge


def resend(db: Session, token: str | None) -> str:
    challenge = _find_active(db, token, _now())
    user = db.get(User, challenge.user_id)
    if not user:
        raise _expired()
    lock_account(db, user.id)
    db.refresh(user)
    challenge = _find_active(db, token, _now())
    return issue(db, user, challenge)


def consume(db: Session, token: str | None, code: str, *, reset: bool = False) -> User:
    if reset and not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(400, "Altı rəqəmli kodu daxil et.")
    model = ResetChallenge if reset else LoginChallenge
    now = _now()
    digest = _token_hash(token)
    active = _active(digest, now, model)
    challenge = db.scalar(select(model).where(*active)) if digest else None
    if not challenge:
        if reset:
            raise HTTPException(400, "Kod yanlışdır və ya vaxtı bitib. Yeni kod istə.")
        raise _expired()
    # Match password and email changes, which lock User before deleting challenges.
    lock_account(db, challenge.user_id)
    now = _now()
    active = (*_active(digest, now, model), model.code_mac == challenge.code_mac)
    if not re.fullmatch(r"[0-9]{6}", code):
        raise HTTPException(400, "Altı rəqəmli kodu daxil et.")
    if not hmac.compare_digest(challenge.code_mac, _mac(_secret(), challenge.token_hash, code)):
        attempted = db.execute(update(model).where(*active).values(
            attempts_left=model.attempts_left - 1,
        ))
        db.commit()
        if not attempted.rowcount:
            raise _expired()
        raise HTTPException(400, "Kod yanlışdır və ya vaxtı bitib. Yeni kod istə." if reset else "Giriş kodu yanlışdır.")

    user_id = db.scalar(delete(model).where(*active).returning(model.user_id))
    user = db.get(User, user_id) if user_id is not None else None
    if not user:
        raise _expired()
    # The route commits this deletion together with login or password replacement.
    return user


def purge_expired() -> None:
    now = _now()
    with SessionLocal.begin() as db:
        for model in (LoginSession, LoginChallenge, ResetChallenge):
            db.execute(delete(model).where(model.expires_at <= now))


def invalidate(db: Session, token: str | None) -> None:
    digest = _token_hash(token)
    if digest:
        db.execute(update(LoginChallenge).where(LoginChallenge.token_hash == digest).values(
            code_mac="", attempts_left=0, delivered=False,
        ))
