from contextlib import asynccontextmanager
import asyncio
import logging
from pathlib import Path
from traceback import extract_tb

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import BASE_DIR, settings
from app.db import db_models  # noqa: F401  (registers ORM tables on Base.metadata)
from app.db.application_migration import add_application_metadata
from app.db.admin_audit_migration import add_admin_audit_details
from app.db.database import Base, engine
from app.db.privacy_migration import backfill_analysis_privacy
from app.db.profile_migration import backfill_design_profiles
from app.db.session_migration import add_session_metadata
from app.models.schemas import EvaluationResponse, RoadmapResponse
from app.routers import account, admin, applications, auth, auth_factors, auth_google, auth_passkeys, chat, cv, evaluate, history, match, mentor, privacy, profile, roadmap, share, usability
from app.services.account_email import purge_expired_account_codes
from app.services.admin_audit import purge_expired_admin_audit
from app.routers.auth_google import purge_google_flows
from app.routers.auth_passkeys import purge_passkey_flows
from app.services.authenticator import purge_expired as purge_authenticator_state
from app.services.ai_analyzer import AIAnalysisError
from app.services.inflight import InFlight
from app.services.login_otp import purge_expired as purge_login_state
from app.services.privacy import purge_expired_history
from app.services.provider_budget import ProviderBudgetExceeded, purge_expired as purge_provider_usage
from app.services.request_limits import BetaRequestLimits
from app.services.security_alert_delivery import publish_security_alerts
from app.services.security_events import ApiAccessLogFilter, SecurityEvents
from app.services.upload_limits import RequestBodyLimit


BASE_HTML_POLICY = "frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
DESIGNED_HTML_POLICY = (
    BASE_HTML_POLICY + "; default-src 'self'; script-src 'self'; connect-src 'self'"
    "; form-action 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com"
    "; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:"
)


async def maintain_retained_data(stop: asyncio.Event, security_events: SecurityEvents) -> None:
    minutes = 0
    while not stop.is_set():
        await publish_security_alerts(security_events)
        try:
            await asyncio.to_thread(applications.purge_expired_trash)
        except Exception:
            logging.getLogger(__name__).warning("Application trash cleanup failed.")
        try:
            await asyncio.to_thread(purge_expired_account_codes)
            await asyncio.to_thread(purge_google_flows)
            await asyncio.to_thread(purge_passkey_flows)
            await asyncio.to_thread(purge_authenticator_state)
        except Exception:
            logging.getLogger(__name__).warning("Account code cleanup failed.")
        if minutes % 60 == 0:
            try:
                await asyncio.to_thread(purge_login_state)
            except Exception:
                logging.getLogger(__name__).warning("Expired login state cleanup failed.")
            try:
                await asyncio.to_thread(purge_provider_usage)
            except Exception:
                logging.getLogger(__name__).warning("Expired AI budget cleanup failed.")
            try:
                await asyncio.to_thread(purge_expired_admin_audit)
            except Exception:
                logging.getLogger(__name__).warning("Admin audit retention cleanup failed.")
            try:
                await asyncio.to_thread(purge_expired_history)
            except Exception:
                logging.getLogger(__name__).warning("CV retention cleanup failed.")
        minutes += 1
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except TimeoutError:
            pass

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.check_render_config()
    access_logger = logging.getLogger("uvicorn.access")
    api_log_filter = ApiAccessLogFilter()
    access_logger.addFilter(api_log_filter)
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        backfill_design_profiles(engine)
    backfill_analysis_privacy(engine)
    add_session_metadata(engine)
    add_application_metadata(engine)
    add_admin_audit_details(engine)
    app.state.request_limits = BetaRequestLimits()
    app.state.evaluations = InFlight[EvaluationResponse]()
    app.state.roadmaps = InFlight[RoadmapResponse]()
    app.state.mentor_pending = set()
    app.state.security_events = SecurityEvents()
    stop_cleanup = asyncio.Event()
    cleanup = None
    if engine.url.database != ":memory:":
        cleanup = asyncio.create_task(maintain_retained_data(stop_cleanup, app.state.security_events))
    try:
        yield
    finally:
        access_logger.removeFilter(api_log_filter)
        if cleanup:
            stop_cleanup.set()
            await cleanup
        await app.state.evaluations.close()
        await app.state.roadmaps.close()
        await publish_security_alerts(app.state.security_events)


app = FastAPI(title=settings.app_name, version="0.7.0", lifespan=lifespan)
app.add_middleware(RequestBodyLimit)
app.state.request_limits = BetaRequestLimits()
app.state.security_events = SecurityEvents()


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # An error's input may be the entire submitted body, even for a missing field.
    details = []
    for error in exc.errors():
        detail = {key: error[key] for key in ("loc", "msg", "type")}
        bounds = {key: value for key, value in (error.get("ctx") or {}).items()
                  if key in {"min_length", "max_length", "ge", "gt", "le", "lt"}
                  and isinstance(value, (int, float))}
        if bounds:
            detail["ctx"] = bounds
        details.append(detail)
    headers = {"Cache-Control": "no-store"} if request.url.path.startswith("/api/auth/") else None
    return JSONResponse({"detail": details}, status_code=422, headers=headers)


@app.exception_handler(ProviderBudgetExceeded)
async def provider_budget_error(request: Request, exc: ProviderBudgetExceeded):
    request.app.state.security_events.observe_gemini_limit(global_limit=exc.global_limit)
    return await http_exception_handler(request, exc)


@app.exception_handler(AIAnalysisError)
async def analysis_error(_request: Request, exc: AIAnalysisError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


@app.middleware("http")
async def apply_http_policies(request, call_next):
    is_api = request.url.path.startswith("/api/")
    # Browser fetch metadata supplements session checks. Keep OAuth GET redirects working.
    if (is_api and request.method not in {"GET", "HEAD", "OPTIONS"}
            and request.headers.get("sec-fetch-site") == "cross-site"):
        response = JSONResponse({"detail": "Sorğuya icazə verilmir."}, status_code=403)
    else:
        try:
            response = await app.state.request_limits(request, call_next)
        except Exception as error:
            # Provider and database exceptions can contain account data or document content.
            frames = extract_tb(error.__traceback__)
            location = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in frames[-6:])
            logging.getLogger(__name__).error("Request failed (%s) at %s", type(error).__name__, location)
            return await server_error(request, error)
    app.state.security_events.observe(request.method, request.url.path, response.status_code)
    apply_browser_headers(response, designed=request.url.path.startswith("/dizayn/"))
    if request.url.path in {"/dizayn/", "/dizayn/index.html"}:
        # Revalidate the entry point so it discovers the current API client after a deploy.
        response.headers["Cache-Control"] = "no-cache"
    elif request.url.path.startswith(("/api/auth/", "/api/score-share/")):
        response.headers["Cache-Control"] = "no-store"
    elif is_api:
        response.headers["Cache-Control"] = "private, no-store"
    return response


def apply_browser_headers(response, *, designed: bool = False):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if response.headers.get("content-type", "").startswith("text/html"):
        policy = DESIGNED_HTML_POLICY if designed else BASE_HTML_POLICY
        response.headers.setdefault("Content-Security-Policy", policy)
        response.headers.setdefault("X-Frame-Options", "DENY")


app.include_router(auth.router)
app.include_router(auth_google.router)
app.include_router(auth_factors.router)
app.include_router(auth_passkeys.router)
app.include_router(account.router)
app.include_router(admin.router)
app.include_router(cv.router)
app.include_router(match.router)
app.include_router(history.router)
app.include_router(evaluate.router)
app.include_router(roadmap.router)
app.include_router(share.router)
app.include_router(applications.router)
app.include_router(profile.router)
app.include_router(mentor.router)
app.include_router(chat.router)
app.include_router(usability.router)
app.include_router(privacy.router)


@app.exception_handler(500)
async def server_error(request: Request, _error: Exception):
    if request.method in {"GET", "HEAD"} and not request.url.path.startswith("/api/") and "text/html" in request.headers.get("accept", ""):
        response = FileResponse(BASE_DIR / "dizayn" / "500.html", status_code=500)
    else:
        response = JSONResponse({"detail": "Xəta baş verdi. Yenidən cəhd et."}, status_code=500)
    response.headers["Cache-Control"] = "no-store"
    apply_browser_headers(response, designed=True)
    return response


@app.exception_handler(404)
async def not_found(request: Request, error: StarletteHTTPException):
    if request.method in {"GET", "HEAD"} and not request.url.path.startswith("/api/") and "text/html" in request.headers.get("accept", ""):
        return FileResponse(BASE_DIR / "dizayn" / "404.html", status_code=404)
    return await http_exception_handler(request, error)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
def homepage():
    return RedirectResponse("/dizayn/", status_code=308)


app.mount("/dizayn", StaticFiles(directory=BASE_DIR / "dizayn", html=True), name="dizayn")
