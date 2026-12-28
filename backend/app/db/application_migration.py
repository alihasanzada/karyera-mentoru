from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.db_models import ApplicationRecord


def add_application_metadata(engine: Engine) -> None:
    with engine.begin() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("applications")}
        add = "ADD COLUMN IF NOT EXISTS" if connection.dialect.name == "postgresql" else "ADD COLUMN"
        for name in ("archived_at", "evaluation_id", "interview_feedback", "deleted_at"):
            if name not in columns:
                sql_type = ApplicationRecord.__table__.c[name].type.compile(dialect=connection.dialect)
                connection.execute(text(f"ALTER TABLE applications {add} {name} {sql_type}"))
