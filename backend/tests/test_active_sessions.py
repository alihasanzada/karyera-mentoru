from datetime import datetime, timedelta, timezone
from hashlib import sha256

from sqlalchemy import create_engine, func, select, text

from app.db.db_models import LoginActivity, LoginSession, User
from app.db.session_migration import add_session_metadata
from auth_helpers import verify_login
from test_account_otp import CREDENTIALS, SIGNUP, database_client

PATH = "/api/account/sessions"
ACTIVITY = "/api/account/login-activity"


def test_login_activity_is_bounded_private_and_preserved_after_logout(tmp_path):
    other = {**SIGNUP, "email": "other-activity@example.test"}
    with database_client(tmp_path / "activity.db") as (client, factory):
        assert client.get(ACTIVITY).status_code == 401
        for entry in (SIGNUP, other):
            assert client.post("/api/auth/signup", json=entry).status_code == 201
        verify_login(client, {"email": other["email"], "password": other["password"]})
        other_cookie = client.cookies.get("session")
        with factory() as db:
            owner_id = db.scalar(select(User.id).where(User.email == SIGNUP["email"]))
            db.add_all([
                LoginActivity(user_id=owner_id, started_at=datetime(2025, 1, day))
                for day in range(1, 23)
            ])
            db.commit()

        client.headers["User-Agent"] = "Example (iPhone; Mobile) private-agent-text"
        response = verify_login(client, CREDENTIALS)
        assert "Max-Age=604800" in response.headers["set-cookie"]
        assert "HttpOnly" in response.headers["set-cookie"]
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get(ACTIVITY).status_code == 401

        client.headers["User-Agent"] = "Example (Windows NT) private-agent-text"
        verify_login(client, CREDENTIALS)
        response = client.get(ACTIVITY)
        assert response.headers["cache-control"] == "private, no-store"
        rows = response.json()
        assert len(rows) == 20
        assert [entry["device_kind"] for entry in rows[:2]] == ["desktop", "mobile"]
        assert all(set(entry) == {"started_at", "device_kind"} for entry in rows)
        assert client.get("/api/account/export").json()["login_activity"] == rows
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(LoginActivity).where(LoginActivity.user_id == owner_id)) == 20
        client.cookies.clear()
        client.cookies.set("session", other_cookie)
        assert len(client.get(ACTIVITY).json()) == 1


def test_list_and_revoke_only_owned_unexpired_sessions(tmp_path):
    other = {**SIGNUP, "email": "other-session@example.test"}
    with database_client(tmp_path / "sessions.db") as (client, factory):
        assert client.get(PATH).status_code == 401
        for entry in (SIGNUP, other):
            assert client.post("/api/auth/signup", json=entry).status_code == 201
        verify_login(client, {"email": other["email"], "password": other["password"]})
        other_token = client.cookies.get("session")
        other_id = client.get(PATH).json()[0]["id"]
        client.headers["User-Agent"] = "Demo (iPhone; Mobile) private-fixture-marker"
        verify_login(client, CREDENTIALS)
        first_token = client.cookies.get("session")
        first_id = client.get(PATH).json()[0]["id"]
        client.headers["User-Agent"] = "Demo (Windows NT 10.0) private-fixture-marker"
        verify_login(client, CREDENTIALS)
        current_token = client.cookies.get("session")

        with factory() as db:
            owner = db.scalar(select(User).where(User.email == SIGNUP["email"]))
            db.add(LoginSession(token_hash="0" * 64, user_id=owner.id,
                                expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)))
            db.commit()
        response = client.get(PATH)
        assert response.headers["cache-control"] == "private, no-store"
        rows = response.json()
        assert len(rows) == 2
        current = next(row for row in rows if row["is_current"])
        previous = next(row for row in rows if not row["is_current"])
        assert current["device_kind"] == "desktop" and current["started_at"] < current["expires_at"]
        assert previous["device_kind"] == "mobile" and previous["id"] == first_id
        assert other_id not in response.text and "private-fixture-marker" not in response.text
        assert current_token not in response.text and sha256(first_token.encode()).hexdigest() not in response.text
        assert client.delete(f"{PATH}/{other_id}").status_code == 404
        assert client.delete(f"{PATH}/{current['id']}").status_code == 409
        assert client.delete(f"{PATH}/{first_id}", headers={"Origin": "https://other.test"}).status_code == 403
        assert client.delete(f"{PATH}/{first_id}").status_code == 200
        assert [row["id"] for row in client.get(PATH).json()] == [current["id"]]
        for token, expected in ((first_token, 401), (current_token, 200), (other_token, 200)):
            client.cookies.clear()
            client.cookies.set("session", token)
            assert client.get("/api/auth/me").status_code == expected


def test_session_migration_preserves_legacy_rows_and_is_repeatable():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE login_sessions (token_hash VARCHAR(64) PRIMARY KEY, user_id INTEGER, expires_at DATETIME)"
        ))
        connection.execute(text("INSERT INTO login_sessions VALUES ('legacy', 1, '2030-01-01 00:00:00')"))
    add_session_metadata(engine)
    add_session_metadata(engine)
    with engine.connect() as connection:
        row = connection.execute(select(LoginSession.__table__)).mappings().one()
        assert row["token_hash"] == "legacy" and row["user_id"] == 1
        assert row["expires_at"].year == 2030
        assert row["started_at"] is None and row["device_kind"] is None
    engine.dispose()
