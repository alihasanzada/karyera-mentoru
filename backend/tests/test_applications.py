from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from auth_helpers import verify_login

from app.db.database import Base, get_db
from app.db.application_migration import add_application_metadata
from app.db.db_models import AnalysisRecord
from app.main import app
from app.routers import applications

BODY = {"company": "Acme", "position": "Junior SOC Analyst"}


def _signed_in(email):
    c = TestClient(app)
    credentials = {"email": email, "password": "long-test-password"}
    assert c.post("/api/auth/signup", json={**credentials, "first_name": "Tahir", "last_name": "Məmmədov", "specialty_id": "cybersecurity", "consent": True}).status_code == 201
    verify_login(c, credentials)
    return c


@pytest.fixture()
def clients():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False)

    def override_get_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as anonymous:
            yield _signed_in("a@example.com"), _signed_in("b@example.com"), anonymous
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture()
def client(clients):
    return clients[0]


def _create(client, **extra):
    return client.post("/api/applications", json={**BODY, **extra})


def test_create_defaults_and_list(client):
    r = _create(client)
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "applied"
    assert data["applied_date"] == datetime.now(timezone.utc).date().isoformat()
    assert data["notes"] == "" and data["next_step_date"] is None

    listed = client.get("/api/applications").json()
    assert [x["id"] for x in listed] == [data["id"]]


def test_list_is_newest_first(client):
    first = _create(client, company="First").json()["id"]
    second = _create(client, company="Second").json()["id"]
    ids = [x["id"] for x in client.get("/api/applications").json()]
    assert ids == [second, first]


def test_login_required(clients):
    anon = clients[2]
    assert anon.get("/api/applications").status_code == 401
    assert anon.post("/api/applications", json=BODY).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        {"company": ""},
        {"company": "   "},
        {"position": ""},
        {"company": "x" * 121},
        {"status": "hired"},
        {"notes": "n" * 2001},
        {"applied_date": "not-a-date"},
    ],
)
def test_create_validation(client, bad):
    assert _create(client, **bad).status_code == 422


def test_text_is_stripped(client):
    data = _create(client, company="  Acme  ", position=" Dev ").json()
    assert data["company"] == "Acme" and data["position"] == "Dev"


def test_users_cannot_touch_each_others_applications(clients):
    a, b, _ = clients
    app_id = _create(a).json()["id"]

    assert b.get("/api/applications").json() == []
    assert b.patch(f"/api/applications/{app_id}", json={"status": "offer"}).status_code == 404
    assert b.delete(f"/api/applications/{app_id}").status_code == 404

    still = a.get("/api/applications").json()
    assert len(still) == 1 and still[0]["status"] == "applied"


def test_patch_changes_only_sent_fields(client):
    app_id = _create(client, notes="keep me", next_step="Send portfolio").json()["id"]

    r = client.patch(f"/api/applications/{app_id}", json={"status": "interview"})
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "interview"
    assert data["notes"] == "keep me" and data["next_step"] == "Send portfolio"
    assert data["company"] == "Acme"


def test_patch_empty_body_changes_nothing(client):
    created = _create(client).json()
    r = client.patch(f"/api/applications/{created['id']}", json={})
    assert r.status_code == 200
    assert r.json()["company"] == created["company"]


def test_patch_can_set_and_clear_next_step_date(client):
    app_id = _create(client).json()["id"]
    url = f"/api/applications/{app_id}"

    r = client.patch(url, json={"next_step_date": "2026-11-15"})
    assert r.json()["next_step_date"] == "2026-11-15"

    r = client.patch(url, json={"next_step_date": None})
    assert r.status_code == 200 and r.json()["next_step_date"] is None


@pytest.mark.parametrize("field", ["company", "position", "status", "applied_date", "notes", "next_step"])
def test_patch_rejects_null_for_required_fields(client, field):
    app_id = _create(client).json()["id"]
    r = client.patch(f"/api/applications/{app_id}", json={field: None})
    assert r.status_code == 422


def test_patch_validates_values(client):
    app_id = _create(client).json()["id"]
    url = f"/api/applications/{app_id}"
    assert client.patch(url, json={"status": "hired"}).status_code == 422
    assert client.patch(url, json={"company": "  "}).status_code == 422


def test_patch_unknown_id_is_404(client):
    assert client.patch("/api/applications/9999", json={"status": "offer"}).status_code == 404


def test_delete(client):
    app_id = _create(client).json()["id"]
    r = client.delete(f"/api/applications/{app_id}")
    assert r.status_code == 200 and r.json() == {"deleted": app_id}
    assert client.get("/api/applications").json() == []
    assert client.delete(f"/api/applications/{app_id}").status_code == 404


def test_status_filter(client):
    _create(client, company="One")
    _create(client, company="Two", status="interview")
    _create(client, company="Three", status="interview")

    interviews = client.get("/api/applications", params={"status": "interview"}).json()
    assert sorted(x["company"] for x in interviews) == ["Three", "Two"]
    assert client.get("/api/applications", params={"status": "bogus"}).status_code == 422


def test_per_client_limit(clients, monkeypatch):
    a, b, _ = clients
    monkeypatch.setattr(applications, "MAX_PER_CLIENT", 2)
    assert _create(a).status_code == 201
    assert _create(a).status_code == 201
    assert _create(a).status_code == 400
    assert _create(b).status_code == 201


def test_archive_and_restore_preserve_application_and_account_isolation(clients):
    owner, other, anonymous = clients
    record = _create(owner, notes="Keep interview notes", status="interview", next_step_date="2026-12-30").json()
    path = f"/api/applications/{record['id']}"
    assert record["archived"] is False
    assert anonymous.patch(path, json={"archived": True}).status_code == 401
    assert other.patch(path, json={"archived": True}).status_code == 404
    for invalid in (None, "true", 1):
        assert owner.patch(path, json={"archived": invalid}).status_code == 422
    archived = owner.patch(path, json={"archived": True})
    assert archived.status_code == 200
    assert archived.json()["archived"] is True
    assert owner.get("/api/applications").json() == []
    assert other.get("/api/applications?include_archived=true").json() == []
    assert owner.get("/api/applications?include_archived=true&status=interview").json() == [archived.json()]
    restored = owner.patch(path, json={"archived": False})
    assert restored.status_code == 200
    assert restored.json()["archived"] is False
    assert owner.get("/api/applications").json() == [restored.json()]
    for key in ("id", "company", "position", "status", "notes", "next_step_date", "created_at"):
        assert restored.json()[key] == record[key]


def test_archive_migration_preserves_existing_applications():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE applications (id INTEGER PRIMARY KEY, notes TEXT)"))
            conn.execute(text("INSERT INTO applications VALUES (1, 'Existing notes')"))
        add_application_metadata(engine)
        add_application_metadata(engine)
        with engine.connect() as conn:
            assert conn.execute(text(
                "SELECT id, notes, archived_at, evaluation_id, interview_feedback FROM applications"
            )).one() == (1, "Existing notes", None, None, None)
    finally:
        engine.dispose()


def test_application_can_link_only_own_saved_evaluation_and_preserves_feedback(clients):
    owner, other, _ = clients
    with contextmanager(app.dependency_overrides[get_db])() as db:
        analyses = [
            AnalysisRecord(client_id="user-1", kind="evaluation", filename="own.pdf", result_json="{}"),
            AnalysisRecord(client_id="user-2", kind="evaluation", filename="foreign.pdf", result_json="{}"),
            AnalysisRecord(client_id="user-1", kind="match", filename="match.pdf", result_json="{}"),
        ]
        db.add_all(analyses)
        db.flush()
        own, foreign, match = [entry.id for entry in analyses]
        db.commit()
    assert _create(owner, evaluation_id=foreign).status_code == 404
    assert _create(owner, evaluation_id=match).status_code == 404
    assert _create(other, evaluation_id=own).status_code == 404
    record = _create(owner, evaluation_id=own, interview_feedback="Prepare examples")
    assert record.status_code == 201
    path = f"/api/applications/{record.json()['id']}"
    assert owner.patch(path, json={"evaluation_id": foreign}).status_code == 404
    assert owner.patch(path, json={"interview_feedback": None}).status_code == 422
    archived = owner.patch(path, json={"archived": True}).json()
    assert (archived["evaluation_id"], archived["interview_feedback"]) == (own, "Prepare examples")
    assert owner.delete(f"/api/history/{own}").status_code == 200
    restored = owner.patch(path, json={"archived": False}).json()
    assert restored["evaluation_id"] is None
    assert restored["interview_feedback"] == "Prepare examples"
