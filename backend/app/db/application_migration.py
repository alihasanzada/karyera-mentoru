from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from app.db.db_models import ApplicationRecord


def add_application_archive(engine: Engine) -> None:
    with engine.begin() as connection:
        columns = inspect(connection).get_columns("applications")
        if any(column["name"] == "archived_at" for column in columns):
            return
        add = "ADD COLUMN IF NOT EXISTS" if connection.dialect.name == "postgresql" else "ADD COLUMN"
        sql_type = ApplicationRecord.__table__.c.archived_at.type.compile(dialect=connection.dialect)
        connection.execute(text(f"ALTER TABLE applications {add} archived_at {sql_type}"))
