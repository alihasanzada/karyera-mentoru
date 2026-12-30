import base64
import logging
import secrets
from datetime import timedelta
from functools import partial
from hashlib import sha256
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from google.auth import exceptions
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import SessionLocal, get_db
from app.db.db_models import GoogleFlow, GoogleIdentity, LoginSession, User
from app.deps import VERIFIED_SESSION_PREFIX, current_session
from app.routers.account import CurrentPassword, _check_password, _locked_session
from app.routers.auth import _challenge_response, _finish_primary
from app.services.privacy import lock_account
from app.services import login_otp

router = APIRouter(prefix="/api/auth/google", tags=["Google sign-in"])
COOKIE = "google_flow"
PATH = "/api/auth/google"
FLOW_SECONDS = 300


class GoogleCallbackLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, target, version, status = record.args
            if isinstance(target, str) and target.partition("?")[0].rstrip("/") == PATH + "/callback":
                record.args = (client, method, PATH + "/callback", version, status)
        return True


def _enabled(request: Request) -> bool:
    if not (settings.google_client_id and settings.google_client_secret.get_secret_value() and settings.google_redirect_uri):
        return False
    redirect = urlsplit(settings.google_redirect_uri)
    return (
        redirect.netloc == request.url.netloc and redirect.path == PATH + "/callback"
        and not redirect.query and not redirect.fragment
        and (redirect.scheme == "https" or (not settings.render and redirect.hostname in {"localhost", "127.0.0.1"}))
    )


@router.get("/status")
def google_status(request: Request, db: Session = Depends(get_db)):
    token = request.cookies.get("session", "")
    if settings.auth_mode == "email-otp" and not token.startswith(VERIFIED_SESSION_PREFIX):
        token = ""
    token_hash = sha256(token.encode()).hexdigest() if 0 < len(token) <= 64 else None
    login = db.get(LoginSession, token_hash) if token_hash else None
    enabled = _enabled(request)
    linked = bool(login and login.expires_at > login_otp._now() and db.get(GoogleIdentity, login.user_id))
    return {"enabled": enabled, "linked": linked}


def _start(request: Request, response: Response, db: Session, login: LoginSession | None = None) -> dict:
    if not _enabled(request):
        raise HTTPException(404, "Google ilə giriş hazırda aktiv deyil.")
    previous = request.cookies.get(COOKIE, "")
    if len(previous) == 43:
        db.execute(delete(GoogleFlow).where(GoogleFlow.state_hash == sha256(previous.encode()).hexdigest()))
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    digest = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    db.add(GoogleFlow(
        state_hash=sha256(state.encode()).hexdigest(), nonce=nonce, verifier=verifier,
        user_id=login.user_id if login else None, login_hash=login.token_hash if login else None,
        expires_at=login_otp._now() + timedelta(seconds=FLOW_SECONDS),
    ))
    db.commit()
    response.set_cookie(COOKIE, state, max_age=FLOW_SECONDS, httponly=True, secure=settings.render or request.url.scheme == "https",
                        samesite="lax", path=PATH)
    response.headers["Cache-Control"] = "no-store"
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": settings.google_client_id, "redirect_uri": settings.google_redirect_uri,
        "scope": "openid email", "response_type": "code", "state": state, "nonce": nonce,
        "code_challenge": digest, "code_challenge_method": "S256", "prompt": "select_account",
    })}


@router.post("/start")
def start_google(request: Request, response: Response, db: Session = Depends(get_db)):
    return _start(request, response, db)


@router.post("/link")
def link_google(data: CurrentPassword, request: Request, response: Response, login: LoginSession = Depends(current_session),
                db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    return _start(request, response, db, login)


@router.delete("/link")
def unlink_google(data: CurrentPassword, login: LoginSession = Depends(current_session), db: Session = Depends(get_db)):
    user = _locked_session(db, login.user_id, login.token_hash)
    _check_password(user, data.password)
    db.execute(delete(GoogleIdentity).where(GoogleIdentity.user_id == user.id))
    db.execute(delete(GoogleFlow).where(GoogleFlow.user_id == user.id))
    db.commit()
    return {"ok": True}


def _exchange(code: str, verifier: str, nonce: str) -> tuple[str, str]:
    try:
        response = httpx.post("https://oauth2.googleapis.com/token", timeout=10.0, data={
            "code": code, "code_verifier": verifier, "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret.get_secret_value(), "grant_type": "authorization_code",
            "redirect_uri": settings.google_redirect_uri,
        })
        response.raise_for_status()
        claims = id_token.verify_oauth2_token(
            response.json()["id_token"], partial(GoogleRequest(), timeout=10), settings.google_client_id,
        )
        subject, email = claims["sub"], claims["email"]
        if (claims.get("email_verified") is not True or not isinstance(subject, str) or not subject
                or len(subject) > 255 or not isinstance(email, str) or claims.get("nonce") != nonce):
            raise ValueError("Invalid claims")
        return subject, email.strip().lower()
    except (httpx.HTTPError, exceptions.GoogleAuthError, KeyError, TypeError, ValueError) as error:
        raise HTTPException(400, "Google hesabını təsdiqləmək mümkün olmadı.") from error


@router.get("/callback")
def google_callback(request: Request, code: str = Query("", max_length=2048), state: str = Query("", max_length=128),
                    db: Session = Depends(get_db)):
    response = RedirectResponse("/dizayn/#google-error", status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })
    response.delete_cookie(COOKIE, path=PATH)
    cookie = request.cookies.get(COOKIE)
    if (not _enabled(request) or not code or not login_otp._token_hash(state) or not login_otp._token_hash(cookie)
            or not secrets.compare_digest(state, cookie)):
        return response
    flow = db.execute(delete(GoogleFlow).where(
        GoogleFlow.state_hash == sha256(state.encode()).hexdigest(), GoogleFlow.expires_at > login_otp._now(),
    ).returning(GoogleFlow.user_id, GoogleFlow.login_hash, GoogleFlow.verifier, GoogleFlow.nonce)).one_or_none()
    db.commit()
    if flow is None:
        return response
    try:
        subject, email = _exchange(code, flow.verifier, flow.nonce)
        if flow.user_id is not None:
            user = _locked_session(db, flow.user_id, flow.login_hash)
            if user.email != email:
                return response
            linked = db.get(GoogleIdentity, user.id)
            if linked is None:
                db.add(GoogleIdentity(user_id=user.id, subject=subject))
            elif linked.subject != subject:
                return response
            db.commit()
            response.headers["Location"] = "/dizayn/#google-linked"
        else:
            user = db.scalar(select(User).join(GoogleIdentity, GoogleIdentity.user_id == User.id).where(
                GoogleIdentity.subject == subject, User.email == email,
            ))
            if user is not None:
                lock_account(db, user.id)
                db.refresh(user)
                identity = db.get(GoogleIdentity, user.id, populate_existing=True)
                if user.email != email or identity is None or identity.subject != subject:
                    user = None
            if user is None:
                response.headers["Location"] = "/dizayn/#google-link-required"
            elif settings.auth_mode == "email-otp":
                token = login_otp.issue(db, user)
                _challenge_response(response, request, token)
                response.headers["Location"] = "/dizayn/#google-verify"
            else:
                result = _finish_primary(response, request, db, user)
                response.status_code = 303
                response.headers["Location"] = "/dizayn/#authenticator-verify" if result.get(
                    "authenticator_required",
                ) else "/dizayn/#kabinet"
    except (HTTPException, IntegrityError):
        db.rollback()
    return response


@router.get("/otp")
def google_otp(request: Request, response: Response, db: Session = Depends(get_db)):
    if not _enabled(request) or settings.auth_mode != "email-otp":
        raise HTTPException(404, "Google ilə giriş hazırda aktiv deyil.")
    now = login_otp._now()
    challenge = login_otp._find_active(db, request.cookies.get(login_otp.OTP_COOKIE), now)
    response.headers["Cache-Control"] = "no-store"
    return {"expires_in": max(1, int((challenge.expires_at - now).total_seconds())),
            "resend_after": max(0, int((challenge.issued_at + timedelta(seconds=login_otp.RESEND_WAIT) - now).total_seconds()))}


def purge_google_flows() -> None:
    with SessionLocal.begin() as db:
        db.execute(delete(GoogleFlow).where(GoogleFlow.expires_at <= login_otp._now()))
