from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.db_models import AdminAuditEvent


def add_admin_audit_details(engine: Engine) -> None:
    with engine.begin() as connection:
        existing = {column["name"] for column in inspect(connection).get_columns("admin_audit_events")}
        for name in ("target_id", "previous_status", "new_status"):
            if name not in existing:
                sql_type = AdminAuditEvent.__table__.c[name].type.compile(dialect=connection.dialect)
                add = "ADD COLUMN IF NOT EXISTS" if connection.dialect.name == "postgresql" else "ADD COLUMN"
                connection.execute(text(f"ALTER TABLE admin_audit_events {add} {name} {sql_type}"))
