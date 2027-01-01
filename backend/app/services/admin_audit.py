from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from app.config import settings
from app.db.database import SessionLocal
from app.db.db_models import AdminAuditEvent


def purge_expired_admin_audit() -> None:
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=settings.admin_audit_retention_days)
    with SessionLocal.begin() as db:
        db.execute(delete(AdminAuditEvent).where(AdminAuditEvent.created_at < cutoff))
