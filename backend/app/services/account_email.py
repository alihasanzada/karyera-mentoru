import hmac
import json
from datetime import timedelta
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.db.database import SessionLocal, upsert
from app.db.db_models import AccountEmailChallenge
from app.services import login_otp
from app.services.otp_email import EmailDeliveryError, send_account_code

SIGNUP_COOKIE = "signup_challenge"


def _binding(purpose: str, email: str, browser: str) -> str:
    return hmac.new(login_otp._secret(), f"account-email:{purpose}:{email}:{browser}".encode(), sha256).hexdigest()


def issue(db: Session, purpose: str, email: str, browser: str, payload: dict) -> None:
    now = login_otp._now()
    binding = _binding(purpose, email, browser)
    previous = db.get(AccountEmailChallenge, (purpose, email))
    code, values = login_otp._new_code(login_otp._secret(), now, previous, binding)
    values["payload_json"] = json.dumps(payload, ensure_ascii=False)
    statement = upsert(db.get_bind(), AccountEmailChallenge).values(purpose=purpose, email=email, **values)
    saved = db.execute(statement.on_conflict_do_update(
        index_elements=[AccountEmailChallenge.purpose, AccountEmailChallenge.email], set_=values,
        where=AccountEmailChallenge.issued_at <= now - timedelta(seconds=login_otp.RESEND_WAIT),
    ))
    if not saved.rowcount:
        db.rollback()
        raise login_otp._rate_limited(previous.issued_at if previous else now, now)
    db.commit()

    matching = (AccountEmailChallenge.purpose == purpose, AccountEmailChallenge.email == email,
                AccountEmailChallenge.code_mac == values["code_mac"])
    try:
        send_account_code(email, code, purpose)
    except EmailDeliveryError:
        db.execute(delete(AccountEmailChallenge).where(*matching))
        db.commit()
        raise HTTPException(503, "Təsdiq kodunu göndərmək alınmadı.") from None
    delivered_at = login_otp._now()
    db.execute(update(AccountEmailChallenge).where(*matching).values(
        delivered=True, issued_at=delivered_at, expires_at=delivered_at + timedelta(seconds=login_otp.OTP_AGE),
    ))
    db.commit()


def consume(db: Session, purpose: str, email: str, browser: str, code: str) -> dict:
    now = login_otp._now()
    row = db.get(AccountEmailChallenge, (purpose, email))
    expected = sha256(_binding(purpose, email, browser).encode()).hexdigest()
    error = HTTPException(400, "Kod yanlışdır və ya vaxtı bitib.")
    if not row or not hmac.compare_digest(row.token_hash, expected) or not row.delivered:
        raise error
    active = (AccountEmailChallenge.purpose == purpose, AccountEmailChallenge.email == email,
              AccountEmailChallenge.token_hash == expected, AccountEmailChallenge.code_mac == row.code_mac,
              AccountEmailChallenge.delivered.is_(True), AccountEmailChallenge.expires_at > now,
              AccountEmailChallenge.attempts_left > 0)
    if not hmac.compare_digest(row.code_mac, login_otp._mac(login_otp._secret(), expected, code)):
        db.execute(update(AccountEmailChallenge).where(*active).values(attempts_left=AccountEmailChallenge.attempts_left - 1))
        db.commit()
        raise error
    payload = db.scalar(delete(AccountEmailChallenge).where(*active).returning(AccountEmailChallenge.payload_json))
    if payload is None:
        raise error
    return json.loads(payload)


def pending_signup(db: Session, email: str, browser: str) -> dict:
    row = db.get(AccountEmailChallenge, ("signup", email))
    expected = sha256(_binding("signup", email, browser).encode()).hexdigest()
    if not row or row.expires_at <= login_otp._now() or not hmac.compare_digest(row.token_hash, expected):
        raise HTTPException(400, "Qeydiyyatı bu brauzerdə yenidən başlat.")
    return json.loads(row.payload_json)


def purge_expired_account_codes() -> None:
    with SessionLocal.begin() as db:
        db.execute(delete(AccountEmailChallenge).where(AccountEmailChallenge.expires_at <= login_otp._now()))
