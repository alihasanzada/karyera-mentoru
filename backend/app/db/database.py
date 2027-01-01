from sqlalchemy import URL, create_engine, make_url
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

def create_database_engine():
    configured_url = settings.database_url.get_secret_value()
    if not configured_url:
        return create_engine(
            URL.create("sqlite", database=str(settings.database_path)),
            connect_args={"check_same_thread": False},
            hide_parameters=True,
        )
    try:
        url = make_url(configured_url)
    except (ArgumentError, ValueError):
        raise RuntimeError("DATABASE_URL must be a PostgreSQL connection URL.") from None
    if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"} or not url.host or not url.database:
        raise RuntimeError("DATABASE_URL must be a PostgreSQL connection URL.")
    if url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
        raise RuntimeError("DATABASE_URL must require TLS.")
    return create_engine(
        url.set(drivername="postgresql+psycopg"),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 10},
    )


def upsert(bind, model):
    if bind.dialect.name == "postgresql":
        return postgres_insert(model)
    return sqlite_insert(model)


engine = create_database_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
