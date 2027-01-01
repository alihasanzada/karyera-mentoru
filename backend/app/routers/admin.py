from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db, upsert
from app.db.db_models import AdminAuditEvent, AdminGrant, AdminSupportStatus, AuthenticatorFactor, LoginSession, SupportRequest, User
from app.deps import AUTHENTICATOR_SESSION_PREFIX, VERIFIED_SESSION_PREFIX, current_session
from app.routers.auth import locked_session_user
from app.services.login_otp import _now

router = APIRouter(prefix="/api/admin", tags=["Administration"])

SUPPORT_VIEWER = "support_viewer"
SUPPORT_QUEUE_READER = "support_queue_reader"
SUPPORT_TRIAGER = "support_triager"
ADMIN_SESSION_AGE = timedelta(minutes=15)
SUPPORT_KINDS = ("support", "bug", "feedback")


def require_permission(role: str):
    def authorize(login: LoginSession = Depends(current_session), session: str | None = Cookie(default=None),
                  db: Session = Depends(get_db)) -> User:
        return authorize_operator(role, login, session, db)

    return authorize


def authorize_operator(role: str, login: LoginSession, session: str | None, db: Session) -> User:
    prefix = VERIFIED_SESSION_PREFIX + AUTHENTICATOR_SESSION_PREFIX
    denied = HTTPException(403, "Bu əməliyyat üçün icazən yoxdur.")
    if settings.auth_mode != "email-otp" or not session or not session.startswith(prefix):
        raise denied
    if not login.started_at or login.started_at <= _now() - ADMIN_SESSION_AGE:
        raise denied
    if db.get(AdminGrant, (login.user_id, role)) is None:
        raise denied

    user = locked_session_user(db, login.user_id, login.token_hash)
    if not login.started_at or login.started_at <= _now() - ADMIN_SESSION_AGE:
        raise denied
    grant = db.get(AdminGrant, (user.id, role), populate_existing=True, with_for_update=True)
    factor = db.get(AuthenticatorFactor, user.id, populate_existing=True)
    if grant is None or factor is None or not factor.enabled:
        raise denied
    return user


@router.post("/support/summary", response_model=dict[str, int])
def support_summary(operator: User = Depends(require_permission(SUPPORT_VIEWER)), db: Session = Depends(get_db)):
    counts = dict(db.execute(
        select(SupportRequest.kind, func.count()).where(SupportRequest.kind.in_(SUPPORT_KINDS))
        .group_by(SupportRequest.kind)
    ).all())
    db.add(AdminAuditEvent(actor_id=operator.id, action="support.summary.read"))
    db.commit()
    return {kind: counts.get(kind, 0) for kind in SUPPORT_KINDS}


SupportStatus = Literal["open", "in_review", "resolved"]


class QueueItem(BaseModel):
    id: int
    kind: str
    created_at: datetime
    status: SupportStatus


class UpdateSupportStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: SupportStatus


@router.post("/support/queue", response_model=list[QueueItem])
def support_queue(operator: User = Depends(require_permission(SUPPORT_QUEUE_READER)),
                  db: Session = Depends(get_db), before: int | None = Query(None, gt=0),
                  limit: int = Query(25, ge=1, le=100)):
    # The list deliberately projects metadata only, including at the DB boundary.
    query = select(SupportRequest.id, SupportRequest.kind, SupportRequest.created_at,
                   func.coalesce(AdminSupportStatus.status, "open").label("status")).outerjoin(
        AdminSupportStatus, AdminSupportStatus.support_id == SupportRequest.id,
    ).where(SupportRequest.kind.in_(SUPPORT_KINDS))
    if before is not None:
        query = query.where(SupportRequest.id < before)
    rows = db.execute(query.order_by(SupportRequest.id.desc()).limit(limit)).mappings().all()
    db.add(AdminAuditEvent(actor_id=operator.id, action="support.queue.read"))
    db.commit()
    return rows


@router.put("/support/{support_id}/status", response_model=UpdateSupportStatus)
def update_support_status(support_id: int, payload: UpdateSupportStatus,
                          operator: User = Depends(require_permission(SUPPORT_TRIAGER)),
                          db: Session = Depends(get_db)):
    available = db.scalar(select(SupportRequest.id).where(
        SupportRequest.id == support_id,
        SupportRequest.kind.in_(SUPPORT_KINDS),
    ).with_for_update())
    if available is None:
        raise HTTPException(404, "Müraciət tapılmadı.")
    current = db.get(AdminSupportStatus, support_id)
    previous = current.status if current else "open"
    if previous != payload.status:
        statement = upsert(db.get_bind(), AdminSupportStatus).values(support_id=support_id, status=payload.status)
        db.execute(statement.on_conflict_do_update(
            index_elements=[AdminSupportStatus.support_id], set_={"status": statement.excluded.status},
        ))
        db.add(AdminAuditEvent(actor_id=operator.id, action="support.status.update", target_id=support_id,
                               previous_status=previous, new_status=payload.status))
    db.commit()
    return payload
