from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import select, update

from app.db.db_models import LoginChallenge, LoginSession, MentorMessage, ResetChallenge, User
from app.routers import auth
from app.services import login_otp
from app.services.otp_email import EmailDeliveryError
from auth_helpers import verify_login
from test_account_otp import CREDENTIALS, SIGNUP, database_client

REQUEST = "/api/auth/password/request"
RESET = "/api/auth/password/reset"
CHANGE = "/api/auth/password/change"
EMAIL = {"email": SIGNUP["email"]}
NEW = "synthetic-updated-password"


@pytest.fixture
def account(tmp_path, monkeypatch):
    mail = Mock()
    monkeypatch.setattr(login_otp, "send_reset_code", mail)
    with database_client(tmp_path / "password.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        yield client, factory, mail


def request(client, mail):
    result = client.post(REQUEST, json=EMAIL)
    assert result.status_code == 202
    assert "httponly" in result.headers["set-cookie"].lower()
    assert mail.call_args.args[0] == EMAIL["email"]
    code = mail.call_args.args[1]
    assert code not in result.text
    return {**EMAIL, "code": code, "new_password": NEW}


def test_purge_removes_expired_login_state_and_preserves_valid_rows(account, delivered_mail, monkeypatch):
    client, factory, mail = account
    verify_login(client, CREDENTIALS)
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 202
    request(client, mail)
    now = login_otp._now()
    with factory.begin() as db:
        db.add(LoginSession(token_hash="e" * 64, user_id=1, expires_at=now))
        db.execute(update(ResetChallenge).values(expires_at=now))
    monkeypatch.setattr(login_otp, "SessionLocal", factory)
    monkeypatch.setattr(login_otp, "_now", lambda: now)
    login_otp.purge_expired()
    assert client.get("/api/auth/me").status_code == 200
    with factory() as db:
        assert db.get(LoginSession, "e" * 64) is None
        assert db.scalar(select(ResetChallenge)) is None
        assert db.scalar(select(LoginChallenge)) is not None


def test_reset_revokes_sessions_and_pending_login(account, delivered_mail):
    client, factory, mail = account
    verify_login(client, CREDENTIALS)
    old = client.cookies.get("session")
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 202
    login_code = delivered_mail.call_args.args[1]
    login_cookie = client.cookies.get("login_challenge")
    payload = request(client, mail)
    cookie = client.cookies.get("reset_challenge")
    with factory() as db:
        record = db.scalar(select(ResetChallenge))
        assert record.code_mac != payload["code"] and record.token_hash != cookie
    assert client.post(RESET, json=payload).status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.update({"session": old, "login_challenge": login_cookie, "reset_challenge": cookie})
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/otp/verify", json={"code": login_code}).status_code == 410
    assert client.post(RESET, json=payload).status_code == 400
    with factory() as db:
        assert db.scalar(select(LoginSession)) is None
        assert db.scalar(select(User)).password_hash != NEW


def test_login_rechecks_credentials_after_acquiring_account_lock(account, delivered_mail, monkeypatch):
    client, _, _ = account
    lock_account = auth.lock_account

    def lock_after_password_change(db, user_id):
        lock_account(db, user_id)
        db.execute(update(User).where(User.id == user_id).values(
            password_hash=auth._hash_password(NEW, b"test-salt-bytes!"),
        ).execution_options(synchronize_session=False))

    monkeypatch.setattr(auth, "lock_account", lock_after_password_change)
    response = client.post("/api/auth/login", json=CREDENTIALS)
    assert response.status_code == 401
    assert "session" not in response.cookies
    delivered_mail.assert_not_called()


def test_reset_requires_new_password_then_otp(account):
    client, _, mail = account
    payload = request(client, mail)
    assert client.post(RESET, json=payload).status_code == 200
    assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 401
    verify_login(client, {**EMAIL, "password": NEW})


def test_cooldown_unknown_email_and_delivery_failure(account):
    client, _, mail = account
    unknown = client.post(REQUEST, json={"email": "absent@example.test"})
    assert not mail.called
    mail.side_effect = EmailDeliveryError()
    payload = request(client, mail)
    again = client.post(REQUEST, json=EMAIL)
    assert again.status_code == unknown.status_code == 202
    assert again.json() == unknown.json()
    assert mail.call_count == 1
    assert client.post(RESET, json=payload).status_code == 400
    assert client.get("/api/auth/me").status_code == 401


def test_wrong_browser_and_account_and_cooldown(account):
    client, _, mail = account
    payload = request(client, mail)
    assert client.post(REQUEST, json=EMAIL).status_code == 202
    assert mail.call_count == 1
    assert client.post(RESET, json={**payload, "email": "other@example.test"}).status_code == 400
    cookie = client.cookies.get("reset_challenge")
    client.cookies.clear()
    assert client.post(RESET, json=payload).status_code == 400
    client.cookies.set("reset_challenge", cookie)
    assert client.post(RESET, json=payload).status_code == 200


def test_attempt_limit(account):
    client, _, mail = account
    payload = request(client, mail)
    wrong = f"{(int(payload['code']) + 1) % 1000000:06d}"
    for _ in range(5):
        assert client.post(RESET, json={**payload, "code": wrong}).status_code == 400
    assert client.post(RESET, json=payload).status_code == 400


def test_expiry_and_resend(account, monkeypatch):
    client, _, mail = account
    first = request(client, mail)
    now = login_otp._now()
    monkeypatch.setattr(login_otp, "_now", lambda: now + timedelta(seconds=301))
    assert client.post(RESET, json=first).status_code == 400
    second = request(client, mail)
    assert mail.call_count == 2
    assert client.post(RESET, json=second).status_code == 200


def test_password_change_and_global_logout(account):
    client, factory, mail = account
    data = {"current_password": CREDENTIALS["password"], "new_password": NEW}
    assert client.post(CHANGE, json=data).status_code == 401
    verify_login(client, CREDENTIALS)
    assert client.post(CHANGE, json={**data, "current_password": "invalid"}).status_code == 403
    payload = request(client, mail)
    assert client.post(CHANGE, json=data).status_code == 200
    assert client.post(RESET, json=payload).status_code == 400
    assert client.get("/api/auth/me").status_code == 401
    verify_login(client, {**EMAIL, "password": NEW})
    assert client.post("/api/auth/logout-all").status_code == 200
    with factory() as db:
        assert db.scalar(select(LoginSession)) is None


def test_logout_all_revokes_two_sessions_and_preserves_other_account(account):
    client, _, _ = account
    other = {**SIGNUP, "email": "unrelated@example.test"}
    assert client.post("/api/auth/signup", json=other).status_code == 201
    verify_login(client, {"email": other["email"], "password": other["password"]})
    unrelated = client.cookies.get("session")
    verify_login(client, CREDENTIALS)
    first = client.cookies.get("session")
    verify_login(client, CREDENTIALS)
    second = client.cookies.get("session")
    assert first != second
    assert client.post("/api/auth/logout-all").status_code == 200
    for token, expected in [(first, 401), (second, 401), (unrelated, 200)]:
        client.cookies.clear()
        client.cookies.set("session", token)
        assert client.get("/api/auth/me").status_code == expected


def test_clear_history_is_scoped_to_session(account):
    client, factory, _ = account
    path = "/api/mentor/history"
    assert client.delete(path).status_code == 401
    other = {**SIGNUP, "email": "second@example.test"}
    assert client.post("/api/auth/signup", json=other).status_code == 201
    with factory() as db:
        for user in db.scalars(select(User)):
            db.add(MentorMessage(user_id=user.id, question="Test", answer="Demo"))
        db.commit()
    verify_login(client, CREDENTIALS)
    assert len(client.get(path).json()) == 1
    assert client.delete(path).status_code == 200
    assert client.get(path).json() == []
    verify_login(client, {"email": other["email"], "password": other["password"]})
    assert len(client.get(path).json()) == 1


def test_rate_limits_and_origin(account):
    client, _, mail = account
    assert client.post(REQUEST, json=EMAIL, headers={"Origin": "https://other.test"}).status_code == 403
    for _ in range(11):
        assert client.post(REQUEST, json=EMAIL).status_code == 202
    assert client.post(REQUEST, json=EMAIL).status_code == 429
    assert mail.call_count == 1
