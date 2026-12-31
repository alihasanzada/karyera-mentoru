from io import BytesIO
import logging
from datetime import date
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from sqlalchemy import select

from app.config import settings
from app.db.db_models import AccountEmailChallenge, AdminAuditEvent, AdminGrant, ApplicationRecord, LoginSession, MentorMessage, ProviderUsage, User, UserProfile
from app.routers import auth_google
from app.services import account_email, login_otp
from app.services.security_events import ApiAccessLogFilter
from app.services.otp_email import EmailDeliveryError
from test_account_otp import SIGNUP, database_client
from auth_helpers import verify_login


def test_verified_signup_waits_for_code_and_keeps_browser_binding(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "verify_signup_email", True)
    monkeypatch.setattr(settings, "otp_secret", type(settings.otp_secret)("m" * 40))
    deliveries = []
    monkeypatch.setattr(account_email, "send_account_code", lambda *args: deliveries.append(args))
    with database_client(tmp_path / "signup.db") as (client, factory):
        start = client.post("/api/auth/signup", json=SIGNUP)
        assert start.status_code == 202 and client.cookies.get("session") is None
        assert client.post("/api/auth/signup/resend", json={"email": SIGNUP["email"]}).status_code == 429
        code = deliveries[-1][1]
        with factory() as db:
            assert db.scalar(select(User)) is None
            record = db.scalar(select(AccountEmailChallenge))
            assert SIGNUP["password"] not in record.payload_json and code != record.code_mac
        cookie = client.cookies.get("signup_challenge")
        client.cookies.clear()
        assert client.post("/api/auth/signup/verify", json={"email": SIGNUP["email"], "code": code}).status_code == 400
        client.cookies.set("signup_challenge", cookie)
        wrong = "000001" if code == "000000" else "000000"
        assert client.post("/api/auth/signup/verify", json={"email": SIGNUP["email"], "code": wrong}).status_code == 400
        assert client.post("/api/auth/signup/verify", json={"email": SIGNUP["email"], "code": code}).status_code == 201
        assert client.cookies.get("session") is None
        assert client.post("/api/auth/signup/verify", json={"email": SIGNUP["email"], "code": code}).status_code == 400


def test_signup_delivery_failure_never_creates_account(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "verify_signup_email", True)
    monkeypatch.setattr(settings, "otp_secret", type(settings.otp_secret)("m" * 40))

    def unavailable(*_):
        raise EmailDeliveryError()

    monkeypatch.setattr(account_email, "send_account_code", unavailable)
    with database_client(tmp_path / "failed-signup.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 503
        with factory() as db:
            assert db.scalar(select(User)) is None
            assert db.scalar(select(AccountEmailChallenge)) is None


def test_email_change_reauthenticates_and_revokes_previous_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "otp_secret", type(settings.otp_secret)("m" * 40))
    deliveries, notices = [], []
    monkeypatch.setattr(account_email, "send_account_code", lambda *args: deliveries.append(args))
    monkeypatch.setattr("app.routers.account.notify_email_change", notices.append)
    with database_client(tmp_path / "changed-email.db") as (client, factory):
        original = client.post("/api/auth/signup", json=SIGNUP).json()
        credentials = {"email": SIGNUP["email"], "password": SIGNUP["password"]}
        prior = verify_login(client, credentials).cookies["session"]
        verify_login(client, credentials)
        current = client.cookies["session"]
        with factory.begin() as db:
            db.add(AdminGrant(user_id=original["id"], role="support_viewer"))
        address = "changed-address@example.test"
        assert client.post("/api/account/email/request", json={"email": address, "password": "wrong"}).status_code == 403
        assert client.post("/api/account/email/request", json={**credentials, "email": address}).status_code == 202
        code = deliveries[-1][1]
        client.cookies.clear()
        client.cookies.set("session", prior)
        assert client.post("/api/account/email/verify", json={"email": address, "code": code}).status_code == 400
        client.cookies.clear()
        client.cookies.set("session", current)
        assert client.post("/api/account/email/verify", json={"email": address, "code": code}).status_code == 200
        assert notices == [SIGNUP["email"]]
        with factory() as db:
            assert not db.scalars(select(LoginSession)).all()
            assert db.get(User, original["id"]).email == address
            assert db.get(AdminGrant, (original["id"], "support_viewer")) is None
            assert db.get(UserProfile, original["id"]) is not None
        assert client.post("/api/auth/login", json=credentials).status_code == 401
        verify_login(client, {**credentials, "email": address})


def test_avatar_is_reencoded_and_account_erasure_keeps_other_users_isolated(tmp_path):
    stream = BytesIO()
    Image.new("RGB", (480, 300), "darkgreen").save(stream, "PNG")
    with database_client(tmp_path / "delete-account.db") as (client, factory):
        other = {**SIGNUP, "email": "other-identity@example.test"}
        other_id = client.post("/api/auth/signup", json=other).json()["id"]
        owner_id = client.post("/api/auth/signup", json=SIGNUP).json()["id"]
        credentials = {"email": SIGNUP["email"], "password": SIGNUP["password"]}
        verify_login(client, credentials)
        assert client.get("/api/account/avatar").status_code == 204
        assert client.put("/api/account/avatar", files={"file": ("form.svg", "<svg/>", "image/svg+xml")}).status_code == 422
        assert client.put("/api/account/avatar", files={"file": ("avatar.png", stream.getvalue(), "image/png")}).status_code == 200
        photo = client.get("/api/account/avatar")
        assert photo.headers["content-type"] == "image/jpeg"
        assert photo.headers["cache-control"] == "private, no-store"
        with Image.open(BytesIO(photo.content)) as avatar:
            assert avatar.size == (256, 256) and not avatar.getexif()
        with factory() as db:
            db.add(AdminGrant(user_id=owner_id, role="support_viewer"))
            db.add(AdminAuditEvent(actor_id=owner_id, action="support.summary.read"))
            db.add(MentorMessage(user_id=owner_id, question="My question", answer="My answer"))
            db.add(MentorMessage(user_id=other_id, question="Other question", answer="Other answer"))
            db.add(ApplicationRecord(client_id=f"user-{owner_id}", company="Example", position="Intern", applied_date=date.today()))
            db.add_all(ProviderUsage(scope=scope, period=86400, window_start=0, attempts=1)
                       for scope in (0, owner_id, other_id))
            db.commit()
        assert client.request("DELETE", "/api/account", json={
            "password": "wrong", "confirm_email": SIGNUP["email"],
        }).status_code == 403
        assert client.request("DELETE", "/api/account", json={
            "password": SIGNUP["password"], "confirm_email": SIGNUP["email"],
        }).status_code == 200
        with factory() as db:
            assert db.get(User, owner_id) is None
            assert db.get(User, other_id) is not None
            assert db.scalars(select(MentorMessage.user_id)).all() == [other_id]
            assert not db.scalars(select(ApplicationRecord)).all()
            assert set(db.scalars(select(ProviderUsage.scope))) == {0, other_id}
            assert db.get(AdminGrant, (owner_id, "support_viewer")) is None
            assert db.scalar(select(AdminAuditEvent.actor_id)) == owner_id
        assert client.get("/api/account/avatar").status_code == 401
        recreated = client.post("/api/auth/signup", json=SIGNUP)
        assert recreated.json()["id"] > owner_id


def test_google_link_requires_password_state_and_preserves_email_otp(tmp_path, monkeypatch):
    root = "https://testserver/api/auth/google"
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "google_client_id", "browser-fixture")
    monkeypatch.setattr(settings, "google_client_secret", type(settings.google_client_secret)("synthetic-secret"))
    monkeypatch.setattr(settings, "google_redirect_uri", root + "/callback")
    monkeypatch.setattr(settings, "otp_secret", type(settings.otp_secret)("m" * 40))
    monkeypatch.setattr(auth_google, "_exchange", lambda *args: ("verified-google-subject", SIGNUP["email"]))
    codes = []
    monkeypatch.setattr(login_otp, "send_login_code", lambda _email, code: codes.append(code))
    with database_client(tmp_path / "google-link.db") as (client, _):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        credentials = {"email": SIGNUP["email"], "password": SIGNUP["password"]}
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        assert client.post(root + "/link", json={"password": "bad"}).status_code == 403
        start = client.post(root + "/link", json={"password": SIGNUP["password"]})
        state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
        assert client.get(root + "/callback", params={"code": "fixture", "state": "bad"},
                          follow_redirects=False).headers["location"].endswith("#google-error")
        start = client.post(root + "/link", json={"password": SIGNUP["password"]})
        state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
        assert client.get(root + "/callback", params={"code": "fixture", "state": state},
                          follow_redirects=False).headers["location"].endswith("#google-linked")
        assert client.get(root + "/status").json()["linked"]
        client.cookies.clear()
        monkeypatch.setattr(settings, "auth_mode", "email-otp")
        start = client.post(root + "/start")
        state = parse_qs(urlsplit(start.json()["url"]).query)["state"][0]
        result = client.get(root + "/callback", params={"code": "fixture", "state": state}, follow_redirects=False)
        assert result.headers["location"].endswith("#google-verify")
        assert client.cookies.get("session") is None and len(codes) == 1
        assert client.get(root + "/otp").status_code == 200
        assert client.post("https://testserver/api/auth/otp/verify", json={"code": codes[0]}).status_code == 200
        assert client.get(root + "/status").json()["linked"]


def test_google_callback_access_log_omits_query_credentials():
    for suffix in ("", "/"):
        target = f"/api/auth/google/callback{suffix}?code=synthetic-secret&state=fixture"
        record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', (
            "local", "GET", target, "1.1", 303,
        ), None)
        assert ApiAccessLogFilter().filter(record)
        assert "synthetic-secret" not in record.getMessage()
        assert "/api/auth/google/callback" in record.getMessage()
