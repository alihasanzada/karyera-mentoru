from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from sqlalchemy import select

from app.db.db_models import AnalysisRecord, ApplicationRecord, EvaluationCache, MentorMessage, PrivacyPreferences, RoadmapRecord, User
from app.routers import cv, evaluate
from app.services.privacy import mask_contacts
from test_api import evaluation
from auth_helpers import verify_login
from test_account_otp import CREDENTIALS, SIGNUP, database_client


PATH = "/api/account/privacy"
EVAL = "/api/evaluate"
SETTINGS = {"allow_cv_processing": True, "mask_contacts": False, "retention_days": None}


def login(client, signup=SIGNUP):
    assert client.post("/api/auth/signup", json=signup).status_code == 201
    verify_login(client, {"email": signup["email"], "password": signup["password"]})


def analyze(client, private=False, filename="sample.pdf"):
    return client.post(EVAL, files={"file": (filename, b"%PDF synthetic", "application/pdf")},
                       data={"field_id": "cybersecurity", "consent": "true",
                             "private_mode": str(private).lower()})


def test_private_analysis_bypasses_saved_cache_and_creates_no_record(tmp_path, monkeypatch, evaluation):
    monkeypatch.setattr(evaluate, "read_pdf", AsyncMock(return_value=("CV synthetic text", 1)))
    provider = AsyncMock(side_effect=lambda text, field, filename, pages: evaluation.model_copy(update={"filename": filename}))
    monkeypatch.setattr(evaluate, "evaluate_cv", provider)
    with database_client(tmp_path / "private.db") as (client, factory):
        login(client)
        first = analyze(client)
        assert first.status_code == 200 and first.json()["evaluation_id"]
        private = analyze(client, private=True)
        assert private.status_code == 200 and private.json()["evaluation_id"] is None
        assert private.headers["cache-control"] == "private, no-store"
        assert provider.await_count == 2
        assert client.get("/api/history?kind=evaluation").json()[0]["id"] == first.json()["evaluation_id"]
        with factory() as db:
            assert len(list(db.scalars(select(AnalysisRecord.id)))) == 1
            assert len(list(db.scalars(select(EvaluationCache.key)))) == 1
        assert analyze(client).status_code == 200
        assert provider.await_count == 2


def test_masking_and_consent_before_provider_or_cache(tmp_path, monkeypatch, evaluation):
    profile_name = SIGNUP["first_name"] + " " + SIGNUP["last_name"]
    text = profile_name + "\ncareers@example.test\n+994 50 123 45 67\nPython"
    read = AsyncMock(return_value=(text, 1))
    monkeypatch.setattr(evaluate, "read_pdf", read)
    provider = AsyncMock(return_value=evaluation)
    monkeypatch.setattr(evaluate, "evaluate_cv", provider)
    with database_client(tmp_path / "mask.db") as (client, factory):
        login(client)
        assert client.put(PATH, json={**SETTINGS, "mask_contacts": True}).status_code == 200
        assert analyze(client).status_code == 200
        monkeypatch.setattr(cv, "read_pdf", AsyncMock(return_value=(text, 1)))
        preview = client.post("/api/cv/upload", files={"file": ("sample.pdf", b"%PDF synthetic")},
                              data={"consent": "true"})
        assert preview.status_code == 200
        masked = provider.call_args.args[0]
        assert preview.json()["text"] == masked
        assert masked == "[name hidden]\n[email hidden]\n[phone hidden]\nPython"
        with factory() as db:
            user = db.scalar(select(User))
            assert mask_contacts(db, user.id, "2019 - 2023: Python\nScore: 80") == "2019 - 2023: Python\nScore: 80"
        assert client.put(PATH, json={**SETTINGS, "allow_cv_processing": False}).status_code == 200
        for url in (EVAL, "/api/cv/analyze", "/api/match/analyze", "/api/cv/upload"):
            blocked = client.post(url, files={"file": ("new.pdf", b"synthetic", "application/pdf")},
                                  data={"field_id": "cybersecurity", "consent": "true"})
            assert blocked.status_code == 403
        assert read.await_count == provider.await_count == 1
        assert client.put(PATH, json=SETTINGS).status_code == 200
        assert client.post(EVAL, files={"file": ("new.pdf", b"synthetic", "application/pdf")},
                           data={"field_id": "cybersecurity", "consent": "false"}).status_code == 422


def test_selective_deletion_and_retention_affect_only_owned_records(tmp_path):
    with database_client(tmp_path / "wipe.db") as (client, factory):
        assert client.get(PATH).status_code == 401
        login(client)
        owner_cookie = client.cookies.get("session")
        other = {**SIGNUP, "email": "other-privacy@example.test"}
        login(client, other)
        other_cookie = client.cookies.get("session")
        with factory() as db:
            a, b = [db.scalar(select(User).where(User.email == email)) for email in (SIGNUP["email"], other["email"])]
            rows = []
            old = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=40)
            for user, key, created in ((a, "a", old), (a, "recent", None), (b, "b", old)):
                client_id = f"user-{user.id}"
                row = AnalysisRecord(client_id=client_id, kind="evaluation", filename=f"{key}.pdf",
                                     result_json="{}", cache_key=key)
                if created:
                    row.created_at = created
                db.add(row)
                db.flush()
                db.add_all([EvaluationCache(key=key, result_json="{}"),
                            RoadmapRecord(client_id=client_id, evaluation_id=row.id, llm_json="{}")])
                rows.append(row.id)
            db.add_all([MentorMessage(user_id=a.id, question="own", answer="demo"),
                        MentorMessage(user_id=b.id, question="other", answer="demo")])
            db.commit()
            expired, recent, foreign = rows
        client.cookies.clear()
        client.cookies.set("session", owner_cookie)
        application = client.post("/api/applications", json={
            "company": "Local demo", "position": "Test", "evaluation_id": expired,
        }).json()
        assert application["evaluation_id"] == expired
        change = client.put(PATH, json={**SETTINGS, "retention_days": 30})
        assert change.status_code == 200 and change.json()["removed_analyses"] == 1
        assert [item["id"] for item in client.get("/api/history").json()] == [recent]
        assert client.get("/api/applications").json()[0]["evaluation_id"] is None
        denied = client.post(PATH + "/delete-data", json={"categories": ["mentor"], "confirmed": False})
        assert denied.status_code == 422
        erased = client.post(PATH + "/delete-data", json={"categories": ["analyses", "mentor"], "confirmed": True})
        assert erased.json()["removed"] == {"analyses": 1, "mentor": 1}
        with factory() as db:
            assert list(db.scalars(select(AnalysisRecord.id))) == [foreign]
            assert list(db.scalars(select(EvaluationCache.key))) == ["b"]
            assert list(db.scalars(select(RoadmapRecord.evaluation_id))) == [foreign]
            assert list(db.scalars(select(MentorMessage.question))) == ["other"]
            assert db.get(ApplicationRecord, application["id"]) is not None
        client.cookies.clear()
        client.cookies.set("session", other_cookie)
        assert client.get(PATH).json()["retention_days"] is None


def test_late_provider_response_cannot_write_after_consent_changes(tmp_path, monkeypatch, evaluation):
    monkeypatch.setattr(evaluate, "read_pdf", AsyncMock(return_value=("Synthetic CV", 1)))
    with database_client(tmp_path / "inflight.db") as (client, factory):
        login(client)

        async def provider(*args):
            with factory.begin() as writer:
                user_id = writer.scalar(select(User.id))
                writer.add(PrivacyPreferences(user_id=user_id, revision=1, allow_cv_processing=False))
            return evaluation

        monkeypatch.setattr(evaluate, "evaluate_cv", provider)
        assert analyze(client).status_code == 409
        with factory() as db:
            assert db.scalar(select(AnalysisRecord.id)) is None
            assert db.scalar(select(EvaluationCache.key)) is None
