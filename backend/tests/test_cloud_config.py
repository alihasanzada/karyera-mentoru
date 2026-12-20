from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql, sqlite

from app.config import Settings
from app.db import database
from app.db.db_models import LoginChallenge


def test_neon_url_preserves_tls_and_uses_psycopg(monkeypatch):
    monkeypatch.setattr(database.settings, "database_url", SecretStr(
        "postgresql://fixture:fixture@database.example.test/neondb"
        "?sslmode=require&channel_binding=require"
    ))
    create = Mock()
    monkeypatch.setattr(database, "create_engine", create)

    assert database.create_database_engine() is create.return_value
    url, = create.call_args.args
    assert url.drivername == "postgresql+psycopg"
    assert url.query == {"sslmode": "require", "channel_binding": "require"}
    assert create.call_args.kwargs["hide_parameters"] is True


@pytest.mark.parametrize("url", [
    "fixture-only-malformed-secret",
    "sqlite:///example.db",
    "postgresql://database.example.test/neondb?sslmode=disable",
])
def test_bad_cloud_url_errors_without_echoing_credentials(monkeypatch, url):
    monkeypatch.setattr(database.settings, "database_url", SecretStr(url))
    with pytest.raises(RuntimeError) as error:
        database.create_database_engine()
    assert url not in str(error.value)


def test_render_requires_explicit_cloud_settings():
    settings = Settings(_env_file=None, render=True)
    with pytest.raises(RuntimeError, match="DATABASE_URL is required"):
        settings.check_render_config()
    settings.database_url = SecretStr("postgresql://database.example.test/neondb?sslmode=require")
    with pytest.raises(RuntimeError, match="AUTH_MODE=email-otp"):
        settings.check_render_config()
    settings.auth_mode = "email-otp"
    settings.email_provider = "brevo"
    with pytest.raises(RuntimeError, match="BREVO_API_KEY"):
        settings.check_render_config()
    settings.brevo_api_key = SecretStr("fixture-only-api-key")
    settings.brevo_from_email = "sender@example.test"
    with pytest.raises(RuntimeError, match="OTP_SECRET"):
        settings.check_render_config()
    settings.otp_secret = SecretStr("fixture-only-otp-secret-at-least-32-characters")
    settings.check_render_config()


@pytest.mark.parametrize("dialect", [sqlite.dialect(), postgresql.dialect()])
def test_otp_upsert_compiles_for_both_databases(dialect):
    bind = Mock(dialect=dialect)
    statement = database.upsert(bind, LoginChallenge).values(user_id=1, delivered=False)
    statement = statement.on_conflict_do_update(
        index_elements=[LoginChallenge.user_id], set_={"delivered": False},
        where=LoginChallenge.delivered.is_(False),
    )
    assert "ON CONFLICT (user_id) DO UPDATE" in str(statement.compile(dialect=dialect))
