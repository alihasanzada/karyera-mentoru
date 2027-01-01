from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.db_models import LoginActivity, User

HISTORY_LIMIT = 20


def _recent(user_id: int):
    return select(LoginActivity).where(LoginActivity.user_id == user_id).order_by(
        LoginActivity.started_at.desc(), LoginActivity.id.desc(),
    )


def record_login(db: Session, user_id: int, started_at: datetime, device_kind: str | None) -> None:
    # Postgres locks the account row, and SQLite serializes the insert and prune as writes.
    db.execute(select(User.id).where(User.id == user_id).with_for_update())
    db.add(LoginActivity(user_id=user_id, started_at=started_at, device_kind=device_kind))
    db.flush()
    keep = _recent(user_id).with_only_columns(LoginActivity.id).limit(HISTORY_LIMIT)
    db.execute(delete(LoginActivity).where(LoginActivity.user_id == user_id, LoginActivity.id.not_in(keep)))


def recent_logins(db: Session, user_id: int):
    return [{
        "started_at": entry.started_at.isoformat() + "Z",
        "device_kind": entry.device_kind,
    } for entry in db.scalars(_recent(user_id).limit(HISTORY_LIMIT))]
