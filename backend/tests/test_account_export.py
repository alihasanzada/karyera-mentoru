from datetime import date
from hashlib import sha256

from sqlalchemy import select

from app.db.db_models import AnalysisRecord, ApplicationRecord, MentorMessage, RoadmapCompletion, RoadmapRecord, User
from auth_helpers import verify_login
from test_account_otp import CREDENTIALS, SIGNUP, database_client

PATH = "/api/account/export"


def test_account_export_requires_login_and_works_with_empty_history(tmp_path):
    with database_client(tmp_path / "empty.db") as (client, _):
        assert client.get(PATH).status_code == 401
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        verify_login(client, CREDENTIALS)
        response = client.get(PATH)
        assert response.status_code == 200
        data = response.json()
        assert data["profile"]["name"] == SIGNUP["first_name"]
        assert data["analyses"] == data["roadmaps"] == data["mentor_conversations"] == data["applications"] == []


def test_account_export_only_contains_own_records_and_excludes_auth_secrets(tmp_path):
    other = {**SIGNUP, "email": "private-other@example.test"}
    with database_client(tmp_path / "export.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        assert client.post("/api/auth/signup", json=other).status_code == 201
        verify_login(client, CREDENTIALS)
        session = client.cookies.get("session")
        with factory() as db:
            for email, marker in ((SIGNUP["email"], "Şəxsi"), (other["email"], "other-opaque-marker")):
                user = db.scalar(select(User).where(User.email == email))
                client_id = f"user-{user.id}"
                analysis = AnalysisRecord(client_id=client_id, kind="evaluation", filename=marker + ".pdf",
                                          score=71, result_json='{"summary":"Saved result"}',
                                          consent_version="v1", cache_key="internal-cache-key")
                db.add(analysis)
                db.flush()
                plan = RoadmapRecord(client_id=client_id, evaluation_id=analysis.id, llm_json='{"summary":"plan"}')
                db.add(plan)
                db.flush()
                db.add_all([
                    RoadmapCompletion(roadmap_id=plan.id, task_id=marker + "-task"),
                    ApplicationRecord(client_id=client_id, company=marker, position="Demo",
                                      applied_date=date(2026, 1, 1)),
                    MentorMessage(user_id=user.id, question=marker, answer="Demo"),
                ])
                if email == SIGNUP["email"]:
                    password_hash = user.password_hash
            other_id = user.id
            db.commit()
        response = client.get(PATH, params={"user_id": other_id, "client_id": f"user-{other_id}"})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["content-disposition"] == 'attachment; filename="karyera-mentoru-data.json"'
        payload = response.json()
        assert payload["account"]["email"] == SIGNUP["email"]
        assert [row["filename"] for row in payload["analyses"]] == ["Şəxsi.pdf"]
        assert payload["analyses"][0]["consent_version"] == "v1"
        assert payload["analyses"][0]["result"]["summary"] == "Saved result"
        assert [row["completed_task_ids"] for row in payload["roadmaps"]] == [["Şəxsi-task"]]
        assert payload["roadmaps"][0]["evaluation_id"] == payload["analyses"][0]["id"]
        assert [row["question"] for row in payload["mentor_conversations"]] == ["Şəxsi"]
        assert [row["company"] for row in payload["applications"]] == ["Şəxsi"]
        for private_value in (other["email"], "other-opaque-marker", "internal-cache-key", "password_hash",
                              password_hash, session, sha256(session.encode()).hexdigest()):
            assert private_value not in response.text
