from datetime import timedelta

from cryptography.fernet import Fernet
import pyotp
from pydantic import SecretStr
from sqlalchemy import create_engine, delete, select, text, update

from app.config import settings
from app.db.admin_audit_migration import add_admin_audit_details
from app.db.db_models import AdminAuditEvent, AdminGrant, AnalysisRecord, LoginSession, MentorMessage, SupportRequest
from app.routers.admin import SUPPORT_QUEUE_READER, SUPPORT_TRIAGER, SUPPORT_VIEWER
from app.services import authenticator, login_otp
from auth_helpers import verify_login
from test_account_otp import CREDENTIALS, SIGNUP, database_client

SUMMARY = "/api/admin/support/summary"
FACTOR = "/api/auth/authenticator"


def test_admin_support_summary_requires_recent_strong_auth_and_audits_only_metadata(
    tmp_path, delivered_mail, monkeypatch,
):
    monkeypatch.setattr(settings, "authenticator_key", SecretStr(Fernet.generate_key().decode()))
    now = 1_800_000_000
    monkeypatch.setattr(authenticator, "time", lambda: now)

    with database_client(tmp_path / "admin.sqlite") as (client, factory):
        assert client.post(SUMMARY).status_code == 401
        signup = client.post("/api/auth/signup", json=SIGNUP)
        assert signup.status_code == 201
        operator_id = signup.json()["id"]
        other = client.post("/api/auth/signup", json={**SIGNUP, "email": "other-admin-test@example.test"})
        assert other.status_code == 201
        other_id = other.json()["id"]
        verify_login(client, CREDENTIALS)
        assert client.post(SUMMARY).status_code == 403

        with factory.begin() as db:
            db.add(AdminGrant(user_id=operator_id, role=SUPPORT_VIEWER))
            db.add(SupportRequest(kind="bug", email="private@example.test", message="private report body"))
        assert client.post(SUMMARY).status_code == 403  # A role alone does not satisfy admin authentication.

        password = {"password": CREDENTIALS["password"]}
        setup = client.post(FACTOR + "/setup", json=password)
        assert setup.status_code == 200
        device = pyotp.TOTP(setup.json()["manual_key"])
        enrollment = client.post(FACTOR + "/enable", json={**password, "code": device.at(now)})
        assert enrollment.status_code == 200
        backup_code = enrollment.json()["backup_codes"][0]

        def finish_signin(code):
            client.app.state.request_limits.windows.clear()
            assert client.post("/api/auth/logout").status_code == 200
            assert client.post("/api/auth/login", json=CREDENTIALS).status_code == 202
            email_code = delivered_mail.call_args.args[1]
            otp = client.post("/api/auth/otp/verify", json={"code": email_code})
            assert otp.status_code == 202 and otp.json()["authenticator_required"]
            assert client.post(FACTOR + "/verify", json={"code": code}).status_code == 200

        finish_signin(backup_code)
        assert client.post(SUMMARY).status_code == 403
        now += 30
        finish_signin(device.at(now))

        # This isolated test compresses multiple sign-in and admin flows into one IP window.
        client.app.state.request_limits.windows.clear()
        allowed = client.post(SUMMARY)
        assert allowed.status_code == 200
        assert allowed.json() == {"bug": 1, "feedback": 0, "support": 0}
        assert allowed.headers["Cache-Control"] == "private, no-store"

        queue = "/api/admin/support/queue"
        with factory.begin() as db:
            event = db.scalars(select(AdminAuditEvent)).one()
            assert (event.actor_id, event.action) == (operator_id, "support.summary.read")
            report_id = db.scalar(select(SupportRequest.id))
            cv = AnalysisRecord(client_id=f"user-{other_id}", kind="cv", filename="private-cv.pdf", result_json="{}")
            db.add(cv)
            db.add(MentorMessage(user_id=other_id, question="private question", answer="private answer"))
            db.flush()
            cv_id = cv.id
        status_url = f"/api/admin/support/{report_id}/status"
        assert client.post(queue).status_code == 403
        assert client.put(status_url, json={"status": "resolved"}).status_code == 403
        with factory.begin() as db:
            db.add(AdminGrant(user_id=operator_id, role=SUPPORT_QUEUE_READER))
        results = client.post(queue, params={"limit": 1})
        assert results.status_code == 200
        item, = results.json()
        assert item["id"] == report_id and item["status"] == "open"
        assert set(item) == {"id", "kind", "status", "created_at"}
        assert "private" not in results.text
        assert client.post(queue, params={"before": report_id}).json() == []
        assert client.put(status_url, json={"status": "resolved"}).status_code == 403

        with factory.begin() as db:
            db.delete(db.get(AdminGrant, (operator_id, SUPPORT_QUEUE_READER)))
            db.add(AdminGrant(user_id=operator_id, role=SUPPORT_TRIAGER))
        assert client.post(queue).status_code == 403
        assert client.put(status_url, json={"status": "resolved", "message": "replace content"}).status_code == 422
        assert client.put(status_url, json={"status": "resolved"}).status_code == 200
        assert client.put(status_url, json={"status": "resolved"}).status_code == 200
        assert client.post("/api/admin/cv").status_code == 404
        assert client.post("/api/admin/mentor").status_code == 404
        assert client.get(f"/api/history/{cv_id}").status_code == 404
        assert client.get("/api/mentor/history").json() == []
        with factory.begin() as db:
            db.add(AdminGrant(user_id=operator_id, role=SUPPORT_QUEUE_READER))
        assert client.post(queue).json()[0]["status"] == "resolved"

        with factory.begin() as db:
            event = db.scalars(select(AdminAuditEvent).where(AdminAuditEvent.action == "support.status.update")).one()
            assert (event.actor_id, event.target_id, event.previous_status, event.new_status) == (
                operator_id, report_id, "open", "resolved",
            )
            assert db.get(SupportRequest, report_id).message == "private report body"
            db.execute(update(LoginSession).values(started_at=login_otp._now() - timedelta(minutes=16)))
        assert client.post(SUMMARY).status_code == 403

        with factory.begin() as db:
            db.execute(update(LoginSession).values(started_at=login_otp._now()))
            db.execute(delete(AdminGrant).where(AdminGrant.user_id == operator_id))
        assert client.post(SUMMARY).status_code == 403
        with factory() as db:
            assert len(db.scalars(select(AdminAuditEvent)).all()) == 5


def test_admin_audit_migration_preserves_existing_rows():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE admin_audit_events (id INTEGER PRIMARY KEY, actor_id INTEGER, action TEXT)"))
        connection.execute(text("INSERT INTO admin_audit_events VALUES (1, 2, 'support.summary.read')"))
    add_admin_audit_details(engine)
    add_admin_audit_details(engine)
    with engine.connect() as connection:
        assert connection.execute(text(
            "SELECT actor_id, action, target_id, previous_status, new_status FROM admin_audit_events",
        )).one() == (2, "support.summary.read", None, None, None)
    engine.dispose()
