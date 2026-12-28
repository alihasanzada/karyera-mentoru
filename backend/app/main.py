from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import BASE_DIR, settings
from app.db import db_models  # noqa: F401  (registers ORM tables on Base.metadata)
from app.db.application_migration import add_application_metadata
from app.db.database import Base, engine
from app.db.privacy_migration import backfill_analysis_privacy
from app.db.profile_migration import backfill_design_profiles
from app.db.session_migration import add_session_metadata
from app.models.schemas import EvaluationResponse, RoadmapResponse
from app.routers import account, applications, auth, chat, cv, evaluate, history, match, mentor, profile, roadmap
from app.services.ai_analyzer import AIAnalysisError
from app.services.inflight import InFlight
from app.services.request_limits import BetaRequestLimits

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.check_render_config()
    Base.metadata.create_all(bind=engine)
    if engine.dialect.name == "sqlite":
        backfill_design_profiles(engine)
    backfill_analysis_privacy(engine)
    add_session_metadata(engine)
    add_application_metadata(engine)
    app.state.request_limits = BetaRequestLimits()
    app.state.evaluations = InFlight[EvaluationResponse]()
    app.state.roadmaps = InFlight[RoadmapResponse]()
    try:
        yield
    finally:
        await app.state.evaluations.close()
        await app.state.roadmaps.close()


app = FastAPI(title=settings.app_name, version="0.7.0", lifespan=lifespan)
app.state.request_limits = BetaRequestLimits()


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


@app.exception_handler(AIAnalysisError)
async def analysis_error(_request: Request, exc: AIAnalysisError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


@app.middleware("http")
async def apply_http_policies(request, call_next):
    response = await app.state.request_limits(request, call_next)
    if request.url.path in {"/dizayn/", "/dizayn/index.html"}:
        # Revalidate the entry point so it discovers the current API client after a deploy.
        response.headers["Cache-Control"] = "no-cache"
    return response


app.include_router(auth.router)
app.include_router(account.router)
app.include_router(cv.router)
app.include_router(match.router)
app.include_router(history.router)
app.include_router(evaluate.router)
app.include_router(roadmap.router)
app.include_router(applications.router)
app.include_router(profile.router)
app.include_router(mentor.router)
app.include_router(chat.router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
def homepage():
    return RedirectResponse("/dizayn/", status_code=308)


app.mount("/dizayn", StaticFiles(directory=BASE_DIR / "dizayn", html=True), name="dizayn")
