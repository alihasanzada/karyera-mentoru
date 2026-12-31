from datetime import datetime, timedelta, timezone
from email.errors import HeaderParseError
from email.headerregistry import Address
from hashlib import scrypt, sha256
import re
import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.database import get_db, upsert
from app.config import settings
from app.db.db_models import AccountEmailChallenge, AccountIdCursor, AuthenticatorFactor, AuthenticatorTicket, LoginChallenge, LoginSession, ResetChallenge, User
from app.db.profile_migration import has_legacy_design_columns
from app.deps import AUTHENTICATOR_SESSION_PREFIX, VERIFIED_SESSION_PREFIX, current_session, current_user
from app.models.schemas import ProfileInput
from app.routers.profile import load_profile, store_profile
from app.services import account_email, authenticator, login_otp
from app.services.login_activity import record_login
from app.services.matcher import ROLES
from app.services.privacy import lock_account

router = APIRouter(prefix="/api/auth", tags=["Auth"])
SESSION_DAYS = 7
MIN_PASSWORD = 8

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]


def _known_specialty(value: str) -> str:
    if value not in ROLES:
        raise ValueError("Naməlum ixtisas. Siyahıdan ixtisas seç.")
    return value


class EmailInput(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Düzgün e-poçt daxil et.")
        return value


class Credentials(EmailInput):
    password: str = Field(min_length=1, max_length=128)


class SignupData(Credentials):
    password: str = Field(min_length=MIN_PASSWORD, max_length=128)
    first_name: Name
    last_name: Name
    specialty_id: str
    consent: Literal[True]

    _specialty = field_validator("specialty_id")(_known_specialty)

    @field_validator("email")
    @classmethod
    def deliverable_address(cls, value: str) -> str:
        try:
            address = Address(addr_spec=value)
        except (ValueError, HeaderParseError):
            raise ValueError("Düzgün e-poçt daxil et.") from None
        if not address.domain:
            raise ValueError("Düzgün e-poçt daxil et.")
        return value


class OTPCode(BaseModel):
    code: SecretStr


class PasswordReset(OTPCode, EmailInput):
    new_password: SecretStr = Field(min_length=MIN_PASSWORD, max_length=128)


class PasswordChange(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: SecretStr = Field(min_length=MIN_PASSWORD, max_length=128)


class ProfileUpdate(BaseModel):
    first_name: Name | None = None
    last_name: Name | None = None
    specialty_id: str | None = None

    @field_validator("specialty_id")
    @classmethod
    def known_specialty(cls, value: str | None) -> str | None:
        return None if value is None else _known_specialty(value)


def _public(user: User, profile: ProfileInput) -> dict:
    return {"id": user.id, "email": user.email, "first_name": profile.name,
            "last_name": profile.surname, "specialty_id": profile.field_id}


def _hash_password(password: str, salt: bytes) -> str:
    digest = scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return salt.hex() + ":" + digest.hex()


def _matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split(":")[0])
    return secrets.compare_digest(_hash_password(password, salt), stored)


def _sqlite_account_id(db: Session, *, reserve: int | None = None) -> int | None:
    if db.get_bind().dialect.name != "sqlite":
        return None
    # Keep the owner IDs in persisted user-* records unique even when SQLite deletes its highest row.
    current = select(func.coalesce(func.max(User.id), 0)).scalar_subquery()
    floor = func.max(current, reserve) if reserve is not None else current + 1
    statement = upsert(db.get_bind(), AccountIdCursor).values(singleton=1, last_id=floor)
    next_id = AccountIdCursor.last_id if reserve is not None else AccountIdCursor.last_id + 1
    return db.scalar(statement.on_conflict_do_update(
        index_elements=[AccountIdCursor.singleton], set_={"last_id": func.max(next_id, floor)},
    ).returning(AccountIdCursor.last_id))


def _create_user(db: Session, email: str, password_hash: str) -> User:
    user_id = _sqlite_account_id(db)
    if has_legacy_design_columns(db.connection()):
        # Some design databases have NOT NULL legacy columns without server defaults.
        user_id = db.execute(text(
            "INSERT INTO users (id, email, password_hash, created_at, first_name, last_name, specialty_id) "
            "VALUES (:id, :email, :password_hash, :created_at, '', '', '') RETURNING id"
        ), {"id": user_id, "email": email, "password_hash": password_hash,
            "created_at": datetime.now(timezone.utc).replace(tzinfo=None)}).scalar_one()
        return db.get(User, user_id)
    user = User(id=user_id, email=email, password_hash=password_hash)
    db.add(user)
    db.flush()
    return user


def _device_kind(user_agent: str) -> str | None:
    agent = user_agent[:512].lower()
    if "ipad" in agent or "tablet" in agent or ("android" in agent and "mobile" not in agent):
        return "tablet"
    if any(marker in agent for marker in ("mobile", "iphone", "android")):
        return "mobile"
    if any(marker in agent for marker in ("windows", "macintosh", "x11")):
        return "desktop"
    return None


def _login(response: Response, request: Request, db: Session, user: User, *,
           otp_verified: bool = False, authenticator_verified: bool = False):
    email_prefix = VERIFIED_SESSION_PREFIX if otp_verified else ""
    factor_prefix = AUTHENTICATOR_SESSION_PREFIX if authenticator_verified else ""
    token = email_prefix + factor_prefix + secrets.token_urlsafe(32)
    account = _public(user, load_profile(db, user.id))
    started_at = datetime.now(timezone.utc).replace(tzinfo=None)
    expires_at = started_at + timedelta(days=SESSION_DAYS)
    device_kind = _device_kind(request.headers.get("user-agent", ""))
    record_login(db, user.id, started_at, device_kind)
    db.add(LoginSession(token_hash=sha256(token.encode()).hexdigest(), user_id=user.id, expires_at=expires_at,
                        started_at=started_at, device_kind=device_kind))
    db.commit()
    response.set_cookie("session", token, max_age=SESSION_DAYS * 86400,
                        httponly=True, secure=settings.render or request.url.scheme == "https",
                        samesite="strict", path="/")
    response.headers["Cache-Control"] = "no-store"
    return account


def _finish_primary(response: Response, request: Request, db: Session, user: User, *, otp_verified: bool = False):
    # Primary-auth callers serialize credential checks and session issuance using the user row.
    factor = db.get(AuthenticatorFactor, user.id, populate_existing=True)
    if factor and factor.enabled:
        return authenticator.start_ticket(response, request, db, user.id, otp_verified)
    return _login(response, request, db, user, otp_verified=otp_verified)


def _challenge_response(response: Response, request: Request, token: str) -> dict[str, int]:
    response.set_cookie(login_otp.OTP_COOKIE, token, max_age=login_otp.OTP_AGE,
                        httponly=True, secure=settings.render or request.url.scheme == "https",
                        samesite="strict", path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    return {"expires_in": login_otp.OTP_AGE, "resend_after": login_otp.RESEND_WAIT}


def _complete_signup(db: Session, email: str, password_hash: str, profile: ProfileInput) -> dict:
    try:
        user = _create_user(db, email, password_hash)
        store_profile(db, user.id, profile)
        account = _public(user, profile)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Bu e-poçt artıq qeydiyyatdan keçib.")
    # No session here: the user signs in explicitly after creating the account.
    return account


def _signup_code(db: Session, email: str, payload: dict, browser: str, request: Request, response: Response):
    account_email.issue(db, "signup", email, browser, payload)
    response.set_cookie(account_email.SIGNUP_COOKIE, browser, max_age=login_otp.OTP_AGE + 30,
                        httponly=True, secure=settings.render or request.url.scheme == "https",
                        samesite="strict", path="/api/auth")
    response.status_code = 202
    response.headers["Cache-Control"] = "no-store"
    return {"expires_in": login_otp.OTP_AGE, "resend_after": login_otp.RESEND_WAIT}


@router.post("/signup", status_code=201)
def signup(data: SignupData, request: Request, response: Response, db: Session = Depends(get_db)):
    profile = ProfileInput(name=data.first_name, surname=data.last_name, field_id=data.specialty_id)
    hashed = _hash_password(data.password, secrets.token_bytes(16))
    if not settings.signup_needs_verification:
        return _complete_signup(db, data.email, hashed, profile)
    if db.scalar(select(User.id).where(User.email == data.email)) is not None:
        raise HTTPException(409, "Bu e-poçt artıq qeydiyyatdan keçib.")
    browser = request.cookies.get(account_email.SIGNUP_COOKIE)
    if not login_otp._token_hash(browser):
        browser = secrets.token_urlsafe(32)
    return _signup_code(db, data.email, {"password_hash": hashed, "profile": profile.model_dump()}, browser, request, response)


class SignupVerification(EmailInput, OTPCode):
    code: SecretStr = Field(min_length=6, max_length=6)

    @field_validator("code")
    @classmethod
    def digits_only(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9]{6}", value.get_secret_value()):
            raise ValueError("Altı rəqəmli kodu daxil et.")
        return value


@router.post("/signup/resend", status_code=202)
def resend_signup(data: EmailInput, request: Request, response: Response, db: Session = Depends(get_db)):
    browser = request.cookies.get(account_email.SIGNUP_COOKIE)
    if not settings.signup_needs_verification or not login_otp._token_hash(browser):
        raise HTTPException(400, "Qeydiyyatı bu brauzerdə yenidən başlat.")
    payload = account_email.pending_signup(db, data.email, browser)
    return _signup_code(db, data.email, payload, browser, request, response)


@router.post("/signup/verify", status_code=201)
def verify_signup(data: SignupVerification, request: Request, response: Response, db: Session = Depends(get_db)):
    if not settings.signup_needs_verification:
        raise HTTPException(404, "Qeydiyyat üçün e-poçt təsdiqi aktiv deyil.")
    browser = request.cookies.get(account_email.SIGNUP_COOKIE)
    if not login_otp._token_hash(browser):
        raise HTTPException(400, "Qeydiyyatı bu brauzerdə yenidən başlat.")
    stored = account_email.consume(db, "signup", data.email, browser, data.code.get_secret_value())
    account = _complete_signup(db, data.email, stored["password_hash"], ProfileInput.model_validate(stored["profile"]))
    response.delete_cookie(account_email.SIGNUP_COOKIE, path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    return account


@router.post("/login", responses={202: {"description": "Email verification required"}})
def login(data: Credentials, response: Response, request: Request, db: Session = Depends(get_db)):
    attempt_limits = request.app.state.request_limits.login_attempts
    reservation = attempt_limits.reserve(data.email)
    user = db.scalar(select(User).where(User.email == data.email))
    if not user:
        _hash_password(data.password, b"\0" * 16)
        raise HTTPException(status_code=401, detail="E-poçt və ya parol yanlışdır.")
    verified_hash = user.password_hash
    denied = HTTPException(status_code=401, detail="E-poçt və ya parol yanlışdır.")
    if not _matches(data.password, verified_hash):
        raise denied
    lock_account(db, user.id)
    db.refresh(user)
    if user.password_hash != verified_hash or user.email != data.email:
        raise denied
    attempt_limits.verified(reservation)
    if settings.auth_mode == "email-otp":
        token = login_otp.issue(db, user)
        response.status_code = 202
        return _challenge_response(response, request, token)
    return _finish_primary(response, request, db, user)


def require_email_otp() -> None:
    if settings.auth_mode != "email-otp":
        raise HTTPException(404, "E-poçtla təsdiqləmə aktiv deyil.")


@router.post("/otp/resend", status_code=202, dependencies=[Depends(require_email_otp)])
def resend_otp(response: Response, request: Request,
               login_challenge: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    return _challenge_response(response, request, login_otp.resend(db, login_challenge))


@router.post("/otp/verify", dependencies=[Depends(require_email_otp)])
def verify_otp(data: OTPCode, response: Response, request: Request,
               login_challenge: str | None = Cookie(default=None), db: Session = Depends(get_db)):
    user = login_otp.consume(db, login_challenge, data.code.get_secret_value())
    result = _finish_primary(response, request, db, user, otp_verified=True)
    response.delete_cookie(login_otp.OTP_COOKIE, path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post("/otp/cancel", dependencies=[Depends(require_email_otp)])
def cancel_otp(response: Response, login_challenge: str | None = Cookie(default=None),
               db: Session = Depends(get_db)):
    login_otp.invalidate(db, login_challenge)
    db.commit()
    response.delete_cookie(login_otp.OTP_COOKIE, path="/api/auth")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _public(user, load_profile(db, user.id))


@router.patch("/me")
def update_me(data: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    profile = load_profile(db, user.id)
    names = {"first_name": "name", "last_name": "surname", "specialty_id": "field_id"}
    updates = {names[key]: value for key, value in data.model_dump(exclude_none=True).items()}
    updated = profile.model_copy(update=updates)
    store_profile(db, user.id, updated)
    db.commit()
    return _public(user, updated)


def locked_session_user(db: Session, user_id: int, token_hash: str) -> User:
    lock_account(db, user_id)
    login = db.get(LoginSession, token_hash, populate_existing=True)
    if login is None or login.user_id != user_id or login.expires_at <= login_otp._now():
        raise HTTPException(401, "Sessiya bitib. Yenidən daxil ol.")
    return db.get(User, user_id, populate_existing=True)


def _delete_sessions(db: Session, user_id: int) -> None:
    for model in (LoginSession, LoginChallenge, ResetChallenge, AuthenticatorTicket):
        db.execute(delete(model).where(model.user_id == user_id))
    db.execute(delete(AccountEmailChallenge).where(AccountEmailChallenge.purpose == f"change:{user_id}"))


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie("session", path="/")
    for cookie in (login_otp.OTP_COOKIE, login_otp.RESET_COOKIE, account_email.SIGNUP_COOKIE, authenticator.COOKIE):
        response.delete_cookie(cookie, path="/api/auth")
    response.headers["Cache-Control"] = "no-store"


def _revoke_all(db: Session, user_id: int, response: Response) -> dict:
    _delete_sessions(db, user_id)
    db.commit()
    _clear_session_cookies(response)
    return {"ok": True}


def _replace_password(db: Session, user: User, password: SecretStr, response: Response) -> dict:
    # A stale request must not overwrite a newer password.
    changed = db.execute(update(User).where(
        User.id == user.id, User.password_hash == user.password_hash,
    ).values(password_hash=_hash_password(password.get_secret_value(), secrets.token_bytes(16))))
    if not changed.rowcount:
        db.rollback()
        raise HTTPException(409, "Şifrə artıq dəyişib. Yenidən daxil ol.")
    return _revoke_all(db, user.id, response)


@router.post("/password/request", status_code=202)
def request_reset(data: EmailInput, tasks: BackgroundTasks, response: Response,
                  request: Request, db: Session = Depends(get_db)):
    browser = request.cookies.get(login_otp.RESET_COOKIE) or secrets.token_urlsafe(32)
    token = login_otp.recovery_token(browser, data.email)
    response.set_cookie(login_otp.RESET_COOKIE, browser, max_age=login_otp.OTP_AGE + 30,
                        httponly=True, secure=settings.render or request.url.scheme == "https",
                        samesite="strict", path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    tasks.add_task(login_otp.deliver_reset, db.get_bind(), data.email, token)
    return {"expires_in": login_otp.OTP_AGE, "resend_after": login_otp.RESEND_WAIT}


@router.post("/password/reset")
def reset_password(data: PasswordReset, request: Request, response: Response, db: Session = Depends(get_db)):
    token = login_otp.recovery_token(request.cookies.get(login_otp.RESET_COOKIE), data.email)
    user = login_otp.consume(db, token, data.code.get_secret_value(), reset=True)
    return _replace_password(db, user, data.new_password, response)


@router.post("/password/change")
def change_password(data: PasswordChange, response: Response, login: LoginSession = Depends(current_session),
                    db: Session = Depends(get_db)):
    user = locked_session_user(db, login.user_id, login.token_hash)
    if not _matches(data.current_password.get_secret_value(), user.password_hash):
        raise HTTPException(403, "Cari şifrə yanlışdır.")
    return _replace_password(db, user, data.new_password, response)


@router.post("/logout-all")
def logout_all(response: Response, login: LoginSession = Depends(current_session), db: Session = Depends(get_db)):
    user = locked_session_user(db, login.user_id, login.token_hash)
    return _revoke_all(db, user.id, response)


@router.post("/logout")
def logout(response: Response, request: Request, db: Session = Depends(get_db)):
    pending_hash = login_otp._token_hash(request.cookies.get(authenticator.COOKIE))
    if pending_hash:
        pending = db.get(AuthenticatorTicket, pending_hash)
        if pending:
            lock_account(db, pending.user_id)
            db.execute(delete(AuthenticatorTicket).where(AuthenticatorTicket.token_hash == pending_hash))
    login_otp.invalidate(db, request.cookies.get(login_otp.OTP_COOKIE))
    session = request.cookies.get("session")
    if session:
        login = db.get(LoginSession, sha256(session.encode()).hexdigest())
        if login:
            db.delete(login)
    db.commit()
    _clear_session_cookies(response)
    return {"ok": True}
