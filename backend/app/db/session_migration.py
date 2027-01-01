from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.db_models import LoginSession


def add_session_metadata(engine: Engine) -> None:
    with engine.begin() as connection:
        existing = {column["name"] for column in inspect(connection).get_columns("login_sessions")}
        for name in ("started_at", "device_kind"):
            if name not in existing:
                sql_type = LoginSession.__table__.c[name].type.compile(dialect=connection.dialect)
                add = "ADD COLUMN IF NOT EXISTS" if connection.dialect.name == "postgresql" else "ADD COLUMN"
                connection.execute(text(f"ALTER TABLE login_sessions {add} {name} {sql_type}"))
