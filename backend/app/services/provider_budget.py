from contextvars import ContextVar
from time import time

from fastapi import Depends, HTTPException
from sqlalchemy import delete
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.db.database import SessionLocal, get_db, upsert
from app.db.db_models import ProviderUsage, User
from app.deps import current_user
from app.services.privacy import lock_account


MINUTE = 60
DAY = 86_400
GLOBAL_SCOPE = 0
_budget_scope: ContextVar[tuple[Engine | Connection, int] | None] = ContextVar("provider_budget", default=None)


class ProviderBudgetExceeded(HTTPException):
    def __init__(self, retry_after: int, *, global_limit: bool):
        super().__init__(429, "AI sorğu limiti doldu. Daha sonra yenidən cəhd et.",
                         headers={"Retry-After": str(retry_after)})
        self.global_limit = global_limit


async def provider_budget_scope(user: User = Depends(current_user), db: Session = Depends(get_db)):
    token = _budget_scope.set((db.get_bind(), user.id))
    try:
        yield
    finally:
        _budget_scope.reset(token)


def _reserve(bind: Engine | Connection, user_id: int) -> None:
    with Session(bind) as db, db.begin():
        lock_account(db, user_id)
        now = int(time())
        windows = (
            (user_id, MINUTE, settings.gemini_account_attempts_per_minute),
            (user_id, DAY, settings.gemini_account_attempts_per_day),
            (GLOBAL_SCOPE, DAY, settings.gemini_global_attempts_per_day),
        )
        for scope, period, limit in windows:
            start = now - now % period
            statement = upsert(bind, ProviderUsage).values(
                scope=scope, period=period, window_start=start, attempts=1,
            ).on_conflict_do_update(
                index_elements=[ProviderUsage.scope, ProviderUsage.period, ProviderUsage.window_start],
                set_={"attempts": ProviderUsage.attempts + 1},
                where=ProviderUsage.attempts < limit,
            )
            if db.execute(statement).rowcount == 0:
                raise ProviderBudgetExceeded(start + period - now, global_limit=scope == GLOBAL_SCOPE)


async def reserve_provider_attempt() -> None:
    scope = _budget_scope.get()
    if scope is None:
        raise HTTPException(503, "AI xidməti hazırda əlçatan deyil.")
    await run_in_threadpool(_reserve, *scope)


def purge_expired() -> None:
    # A grace day prevents cleanup from racing a reservation started at midnight.
    cutoff = int(time()) - DAY
    with SessionLocal.begin() as db:
        db.execute(delete(ProviderUsage).where(ProviderUsage.window_start + ProviderUsage.period <= cutoff))
