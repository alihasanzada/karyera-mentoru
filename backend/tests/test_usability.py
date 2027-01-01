from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.db_models import ApplicationRecord, SupportRequest
from app.main import app
from test_account_otp import CREDENTIALS, SIGNUP, database_client
from auth_helpers import verify_login


def test_preferences_require_login_persist_per_account_and_return_session_expiry(tmp_path):
    path = "/api/account/preferences"
    with database_client(tmp_path / "preferences.db") as (client, _):
        assert client.get(path).status_code == 401
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        verify_login(client, CREDENTIALS)
        initial = client.get(path)
        assert initial.status_code == 200
        assert initial.headers["cache-control"] == "private, no-store"
        assert initial.json()["preferences"] is None
        assert datetime.fromisoformat(initial.json()["expires_at"]) > datetime.now(timezone.utc)
        prefs = {"theme": "dark", "language": "ru", "large_text": True, "reduce_motion": True,
                 "onboarding_seen": False}
        assert client.put(path, json=prefs).json() == prefs
        assert client.get(path).json()["preferences"] == prefs
        assert client.get("/api/account/export").json()["preferences"] == prefs
        other = {**SIGNUP, "email": "other-usability@example.test"}
        assert client.post("/api/auth/signup", json=other).status_code == 201
        verify_login(client, {"email": other["email"], "password": other["password"]})
        assert client.get(path).json()["preferences"] is None
        assert client.put(path, json={"language": "invalid"}).status_code == 422


def test_support_forms_accept_all_types_and_rate_limit_public_posts(tmp_path):
    with database_client(tmp_path / "support.db") as (client, factory):
        url = "/api/support"
        support = {"kind": "support", "email": "support-fixture@example.test", "message": "Synthetic question"}
        assert client.post(url, json={**support, "email": None}).status_code == 422
        assert client.post(url, json={"kind": "bug", "message": "x" * 2001}).status_code == 422
        assert client.post(url, json=support, headers={"Origin": "https://other.test"}).status_code == 403
        assert client.post(url, json=support).status_code == 201
        assert client.post(url, json={"kind": "bug", "message": "Synthetic bug report"}).status_code == 201
        assert client.post(url, json={"kind": "feedback", "message": "Synthetic feedback"}).status_code == 201
        assert client.post(url, json=support).status_code == 429
        assert client.get(url).status_code == 405
        with factory() as db:
            assert db.scalars(select(SupportRequest.kind).order_by(SupportRequest.id)).all() == [
                "support", "bug", "feedback",
            ]


def test_application_undo_is_account_scoped_and_time_limited(tmp_path):
    with database_client(tmp_path / "undo.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        verify_login(client, CREDENTIALS)
        owner = client.cookies.get("session")
        app_id = client.post("/api/applications", json={"company": "Demo", "position": "Tester"}).json()["id"]
        path = f"/api/applications/{app_id}"
        assert client.post(path + "/trash").json()["undo_seconds"] == 15
        assert client.get("/api/applications?include_archived=true").json() == []
        other = {**SIGNUP, "email": "other-undo@example.test"}
        assert client.post("/api/auth/signup", json=other).status_code == 201
        verify_login(client, {"email": other["email"], "password": other["password"]})
        assert client.post(path + "/undo-delete").status_code == 404
        client.cookies.clear()
        client.cookies.set("session", owner)
        restored = client.post(path + "/undo-delete")
        assert restored.status_code == 200 and restored.json()["id"] == app_id
        assert client.post(path + "/trash").status_code == 200
        with factory() as db:
            db.get(ApplicationRecord, app_id).deleted_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=16)
            db.commit()
        assert client.post(path + "/undo-delete").status_code == 404


def test_branded_404_and_500_keep_api_errors_as_json(monkeypatch, caplog):
    async def broken(request, call_next):
        raise RuntimeError("synthetic-private-cv-text")

    with TestClient(app, raise_server_exceptions=False) as client:
        missing = client.get("/unavailable-page", headers={"Accept": "text/html"})
        assert missing.status_code == 404 and "Səhifə tapılmadı" in missing.text
        assert client.get("/dizayn/unavailable-page").status_code == 404
        assert client.get("/api/unavailable-page").json() == {"detail": "Not Found"}
        monkeypatch.setattr(app.state, "request_limits", broken)
        response = client.get("/dizayn/", headers={"Accept": "text/html"})
        assert response.status_code == 500 and "Sayt müvəqqəti əlçatan deyil" in response.text
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/unavailable-page").json() == {"detail": "Xəta baş verdi. Yenidən cəhd et."}
        assert "Request failed (RuntimeError)" in caplog.text
        assert "synthetic-private-cv-text" not in caplog.text
