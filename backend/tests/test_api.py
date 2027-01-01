import asyncio
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from google import genai
from google.genai import types
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from auth_helpers import verify_login

from app.db.database import Base, get_db
from app.db.db_models import AnalysisRecord, EvaluationCache, RoadmapCompletion, RoadmapRecord, RoadmapWorkspaceRecord, SupportRequest, UserProfile
from app.main import app
from app.models.schemas import EvaluationLLMOutput, MatchResponse, MentorReply, RoadmapLLMOutput, SkillCheck
from app.routers import cv, evaluate, mentor, roadmap
from app.services import ai_analyzer, history
from app.services.evaluator import assemble_evaluation

def signup(client, email):
    credentials = {"email": email, "password": "long-test-password"}
    response = client.post("/api/auth/signup", json={**credentials, "first_name": "Tahir", "last_name": "Məmmədov", "specialty_id": "cybersecurity", "consent": True})
    assert response.status_code == 201
    assert "session" not in response.cookies
    response = verify_login(client, credentials)
    client.cookies.clear()
    return {"session": response.cookies["session"]}


@pytest.fixture
def api():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)

    def test_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = test_db
    try:
        with TestClient(app) as client:
            yield client, factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture
def pdf_bytes():
    # A real, small text PDF to exercise extraction as well as HTTP upload.
    stream = b"BT /F1 12 Tf 20 100 Td (Skills: Python Linux) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    data = b"%PDF-1.4\n"
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    start = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    return data + f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF".encode()


@pytest.fixture
def evaluation():
    match = MatchResponse(filename="cv.pdf", pages=1, field_id="cybersecurity",
                          field_name="Cybersecurity", match_score=0, readiness="needs_work",
                          required_skills=[], preferred_skills=[], summary="s", action_plan=[])
    return assemble_evaluation("Skills: Python Linux", "cybersecurity", "cv.pdf", 1,
                               EvaluationLLMOutput(summary="s", detected_skills=[], verdicts=[]), match)


def test_health_frontend_and_fields(api):
    client, _ = api
    assert client.get("/health").json() == {"status": "ok"}
    assert "Karyera Mentoru" in client.get("/").text
    assert len(client.get("/api/match/fields").json()) == 122


def test_profile_signup_update_and_isolation(api):
    client, _ = api
    assert client.get("/api/profile").status_code == 401
    result = client.post("/api/auth/signup", json={
        "email": "first@example.com", "password": "long-test-password",
        "first_name": "Samir", "last_name": "Əliyev", "specialty_id": "frontend", "consent": True,
    })
    assert result.status_code == 201
    assert "session" not in result.cookies
    login = verify_login(client, {"email": "first@example.com", "password": "long-test-password"})
    first = {"session": login.cookies["session"]}
    profile = client.get("/api/profile", cookies=first).json()
    assert profile["name"] == "Samir" and profile["field_id"] == "frontend"
    profile["interests"] = "Accessibility"
    profile["skills"] = [" JavaScript "]
    assert client.put("/api/profile", cookies=first, json=profile).status_code == 200
    assert client.patch("/api/auth/me", cookies=first, json={"first_name": "Samirə"}).status_code == 200
    second = signup(client, "second@example.com")
    assert client.get("/api/profile", cookies=second).json()["interests"] == ""
    updated = client.get("/api/profile", cookies=first).json()
    assert (updated["name"], updated["interests"], updated["skills"]) == ("Samirə", "Accessibility", ["JavaScript"])
    assert client.put("/api/profile", cookies=first, json={"field_id": "unknown"}).status_code == 422


def plan_payload(period, ranges):
    return {
        "summary": "Fərdi plan", "gaps": [],
        **{key: {"goal": "Hazırlıq", "milestone": "Nümunə", "tasks": [
            {period: value, "title": f"Tapşırıq {value}", "details": "Məşq et", "deliverable": "Qeyd"},
        ]} for key, value in zip(("foundation", "practice", "interview"), ranges)},
    }


def test_plan_progress_isolation_and_legacy_preservation(api, evaluation, monkeypatch):
    client, factory = api
    first = signup(client, "first@example.com")
    second = signup(client, "second@example.com")
    with factory() as db:
        daily_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        legacy_id = history.save_record(db, "user-1", "evaluation", "old.pdf", evaluation)
        db.add(RoadmapRecord(client_id="user-1", evaluation_id=legacy_id,
                             llm_json=json.dumps(plan_payload("week", (1, 5, 9)))))
        db.commit()
    generate = AsyncMock(return_value=RoadmapLLMOutput.model_validate(plan_payload("day", (1, 8, 15))))
    monkeypatch.setattr(roadmap, "generate_roadmap_plan", generate)
    base = f"/api/roadmap/{daily_id}"
    generated = client.post(base, cookies=first).json()
    assert [phase["tasks"][0]["day"] for phase in generated["roadmap"]] == [1, 8, 15]
    assert [phase["days"] for phase in generated["roadmap"]] == ["1-7", "8-14", "15-21"]
    task = f"{base}/tasks/foundation-0"
    assert client.put(task, cookies=second, json={"completed": True}).status_code == 404
    assert client.put(f"{base}/tasks/foundation-9", cookies=first, json={"completed": True}).status_code == 404
    for _ in range(2):
        assert client.put(task, cookies=first, json={"completed": True}).json()["completed_task_ids"] == ["foundation-0"]
    client.post("/api/auth/logout", cookies=first)
    login = verify_login(client, {"email": "first@example.com", "password": "long-test-password"})
    first = {"session": login.cookies["session"]}
    assert client.get(base, cookies=first).json()["completed_task_ids"] == ["foundation-0"]
    assert client.post(base, cookies=first).json()["completed_task_ids"] == ["foundation-0"]
    legacy = client.post(f"/api/roadmap/{legacy_id}", cookies=first).json()
    assert legacy["format"] == "legacy_weekly"
    assert [phase["days"] for phase in legacy["roadmap"]] == ["1-30", "31-60", "61-90"]
    assert legacy["roadmap"][2]["tasks"][0]["week"] == 9
    generate.assert_awaited_once()
    assert client.delete(f"/api/history/{daily_id}", cookies=first).status_code == 200
    with factory() as db:
        assert db.scalars(select(RoadmapCompletion)).all() == []


def test_roadmap_reset_and_regeneration_preserve_plan_until_success(api, evaluation, monkeypatch):
    client, factory = api
    owner = signup(client, "roadmap-actions@example.com")
    other = signup(client, "roadmap-actions-other@example.com")
    with factory() as db:
        daily = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        weekly = history.save_record(db, "user-1", "evaluation", "old.pdf", evaluation)
        for record_id, payload in ((daily, plan_payload("day", (1, 8, 15))), (weekly, plan_payload("week", (1, 5, 9)))):
            db.add(RoadmapRecord(client_id="user-1", evaluation_id=record_id, llm_json=json.dumps(payload)))
        db.commit()
    base = f"/api/roadmap/{daily}"
    legacy = f"/api/roadmap/{weekly}"
    task = f"{base}/tasks/foundation-0"
    generator = AsyncMock(side_effect=[
        HTTPException(503, "Service unavailable"),
        RoadmapLLMOutput.model_validate(plan_payload("day", (3, 10, 17))),
    ])
    monkeypatch.setattr(roadmap, "generate_roadmap_plan", generator)

    assert client.put(task, cookies=owner, json={"completed": True}).status_code == 200
    original = client.get(base, cookies=owner).json()
    assert client.delete(f"{base}/progress", cookies=other).status_code == 404
    assert client.post(f"{base}/regenerate", cookies=other).status_code == 404
    for _ in range(2):
        response = client.delete(f"{base}/progress", cookies=owner)
        assert response.status_code == 200
        body = response.json()
        assert body["roadmap"] == original["roadmap"]
        assert body["completed_task_ids"] == []
        assert not any(task["completed"] for task in body["workspace"]["tasks"])
    assert client.delete(f"{legacy}/progress", cookies=owner).json()["format"] == "legacy_weekly"
    assert client.post(f"{legacy}/regenerate", cookies=owner).status_code == 409
    assert client.put(task, cookies=owner, json={"completed": True}).status_code == 200
    assert client.post(f"{base}/regenerate", cookies=owner).status_code == 503
    assert client.get(base, cookies=owner).json() == original

    updated = client.post(f"{base}/regenerate", cookies=owner)
    assert updated.status_code == 200
    assert updated.json()["completed_task_ids"] == []
    assert updated.json()["roadmap"][0]["tasks"][0]["day"] == 3
    assert client.get(base, cookies=owner).json() == updated.json()
    assert generator.await_count == 2


def test_roadmap_regeneration_rejects_new_progress_and_disabled_consent(api, evaluation, monkeypatch):
    client, factory = api
    owner = signup(client, "roadmap-stale@example.com")
    with factory() as db:
        identifier = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        record = RoadmapRecord(client_id="user-1", evaluation_id=identifier,
                               llm_json=json.dumps(plan_payload("day", (1, 8, 15))))
        db.add(record)
        db.flush()
        roadmap_id = record.id
        db.commit()

    async def complete_while_waiting(_evaluation):
        with factory() as db:
            db.add(RoadmapCompletion(roadmap_id=roadmap_id, task_id="foundation-0"))
            db.commit()
        return RoadmapLLMOutput.model_validate(plan_payload("day", (3, 10, 17)))

    generator = AsyncMock(side_effect=complete_while_waiting)
    monkeypatch.setattr(roadmap, "generate_roadmap_plan", generator)
    base = f"/api/roadmap/{identifier}"
    assert client.post(f"{base}/regenerate", cookies=owner).status_code == 409
    assert client.get(base, cookies=owner).json()["completed_task_ids"] == ["foundation-0"]
    assert client.put("/api/account/privacy", cookies=owner, json={
        "allow_cv_processing": False, "mask_contacts": False, "retention_days": None,
    }).status_code == 200
    assert client.post(f"{base}/regenerate", cookies=owner).status_code == 403
    generator.assert_awaited_once()


def test_roadmap_workspace_tasks_schedule_bookmarks_and_catalog(api, evaluation):
    client, factory = api
    owner = signup(client, "workspace-owner@example.com")
    other = signup(client, "workspace-other@example.com")
    evaluation.match.required_skills = [SkillCheck(skill="Python", status="missing", evidence="")]
    payload = plan_payload("day", (1, 8, 15))
    payload["gaps"] = [{
        "skill": "Python", "why_it_matters": "Practice",
        "resources": [{"title": "Python Tutorial", "provider": "Python", "search_query": "Python official tutorial",
                       "kind": "docs", "cost": "free"}],
    }]
    with factory() as db:
        identifier = history.save_record(db, "user-1", "evaluation", "workspace.pdf", evaluation)
        db.add(RoadmapRecord(client_id="user-1", evaluation_id=identifier, llm_json=json.dumps(payload)))
        db.commit()

    base = f"/api/roadmap/{identifier}"
    endpoint = f"{base}/workspace"
    initial = client.get(base, cookies=owner).json()["workspace"]
    current = initial

    def change(kind, **data):
        nonlocal current
        response = client.put(endpoint, cookies=owner, json={"kind": kind, "revision": current["revision"], **data})
        assert response.status_code == 200, response.text
        current = response.json()["workspace"]

    content = {"title": "My task", "details": "Practice", "note": "Private note", "day": 1, "minutes": 30}
    assert client.put(endpoint, cookies=other, json={"kind": "add", "task": content, "revision": 0}).status_code == 404
    change("add", task=content)
    custom = next(task for task in current["tasks"] if task["custom"])
    assert client.put(endpoint, cookies=owner, json={"kind": "add", "task": content, "revision": 0}).status_code == 409
    change("edit", id="foundation-0", task={**content, "title": "Edited task"})
    change("skip", id="interview-0", skipped=True)
    change("schedule", schedule={"start_date": "2026-12-30", "daily_minutes": 30})
    change("redistribute", from_day=2)
    days = {task["id"]: task["day"] for task in current["tasks"]}
    assert days["foundation-0"] == 2 and days[custom["id"]] == 3 and days["practice-0"] == 8
    def mentor_plan():
        with factory() as db:
            raw = mentor._contents(db, 1, "Plan?", identifier, False, [])
        for private in ("Private note", "Edited task", "My task", "2026-12-30"):
            assert private not in raw
        return json.loads(raw)["context"]["plan"]

    phases = mentor_plan()["phases"]
    assert phases[0]["next_period"] == 2 and phases[0]["total"] == 2
    assert phases[2]["total"] == 0 and phases[2]["next_period"] is None
    resource_id = initial["resources"][0]["id"]
    change("bookmark", id=resource_id, bookmarked=True)
    change("report", id=resource_id, reason="outdated")
    change("report", id=resource_id, reason="outdated")
    assert current["resources"][0]["bookmarked"] and current["resources"][0]["reported"]

    change("pause", paused=True)
    assert mentor_plan()["paused"] is True
    assert client.put(f"{base}/tasks/{custom['id']}", cookies=owner, json={"completed": True}).status_code == 409
    change("pause", paused=False)
    for task_id in ("foundation-0", "practice-0", custom["id"]):
        assert client.put(f"{base}/tasks/{task_id}", cookies=owner, json={"completed": True}).status_code == 200
    assert client.get("/api/roadmap/catalog", cookies=owner).json() == [
        {"evaluation_id": identifier, "title": "workspace.pdf", "paused": False, "completed": True},
    ]
    assert client.get("/api/roadmap/catalog", cookies=other).json() == []
    assert mentor_plan()["phases"][0]["completed"] == 2
    persisted = client.get(base, cookies=owner).json()["workspace"]
    assert next(task for task in persisted["tasks"] if task["id"] == custom["id"])["note"] == "Private note"
    exported = client.get("/api/account/export", cookies=owner).json()
    assert exported["roadmaps"][0]["workspace"]["edits"][custom["id"]]["note"] == "Private note"
    with factory() as db:
        reports = db.scalars(select(SupportRequest)).all()
        assert len(reports) == 1 and "Python Tutorial" in reports[0].message and reports[0].email is None
    assert client.delete(f"/api/history/{identifier}", cookies=owner).status_code == 200
    with factory() as db:
        assert not db.scalars(select(RoadmapWorkspaceRecord)).all()


def test_roadmap_workspace_redistribution_overflow_preserves_schedule(api, evaluation):
    client, factory = api
    owner = signup(client, "workspace-capacity@example.com")
    with factory() as db:
        identifier = history.save_record(db, "user-1", "evaluation", "capacity.pdf", evaluation)
        db.add(RoadmapRecord(client_id="user-1", evaluation_id=identifier, llm_json=json.dumps(plan_payload("day", (1, 8, 15)))))
        db.commit()
    base = f"/api/roadmap/{identifier}"
    endpoint = f"{base}/workspace"
    before = client.put(endpoint, cookies=owner, json={
        "kind": "schedule", "revision": 0, "schedule": {"start_date": "2026-12-30", "daily_minutes": 15},
    })
    assert before.status_code == 200
    rejected = client.put(endpoint, cookies=owner, json={"kind": "redistribute", "revision": 1, "from_day": 21})
    assert rejected.status_code == 409
    assert client.get(base, cookies=owner).json() == before.json()


def test_roadmap_requires_an_owned_evaluation_record(api, evaluation):
    client, factory = api
    owner = signup(client, "roadmap-owner@example.com")
    other = signup(client, "roadmap-other@example.com")
    with factory() as db:
        match_id = history.save_record(db, "user-1", "match", "cv.pdf", evaluation)
        evaluation_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
    for record_id, cookies in ((match_id, owner), (evaluation_id, other)):
        base = f"/api/roadmap/{record_id}"
        responses = [
            client.get(base, cookies=cookies),
            client.post(base, cookies=cookies),
            client.put(f"{base}/tasks/foundation-0", cookies=cookies, json={"completed": True}),
        ]
        assert [r.status_code for r in responses] == [404, 404, 404]
        assert all(r.json() == {"detail": "Qiymətləndirmə tapılmadı."} for r in responses)


def test_empty_generated_roadmap_is_not_saved_and_can_be_retried(api, evaluation, monkeypatch):
    client, factory = api
    owner = signup(client, "roadmap-retry@example.com")
    with factory() as db:
        evaluation_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
    url = f"/api/roadmap/{evaluation_id}"
    valid = plan_payload("day", (1, 8, 15))
    empty_phase = {**valid, "foundation": {**valid["foundation"], "tasks": []}}
    responses = iter([empty_phase, valid])

    def respond(request):
        assert request.url.path.endswith(":generateContent")
        return httpx.Response(200, json={"candidates": [{
            "content": {"role": "model", "parts": [{"text": json.dumps(next(responses))}]},
            "finishReason": "STOP",
        }]})

    transport = httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False)
    sdk = genai.Client(api_key="test-placeholder", vertexai=False,
                       http_options=types.HttpOptions(httpx_async_client=transport))
    monkeypatch.setattr(ai_analyzer, "_client", sdk)
    monkeypatch.setattr(ai_analyzer.settings, "gemini_models", "test-model")
    monkeypatch.setattr(ai_analyzer, "ROUNDS", 1)
    try:
        assert client.post(url, cookies=owner).status_code == 502
        assert not client.get(url, cookies=owner).json()["generated"]
        with factory() as db:
            assert db.scalar(select(RoadmapRecord)) is None
        generated = client.post(url, cookies=owner)
        assert generated.status_code == 200
        assert generated.json()["generated"]
        assert [phase["tasks"][0]["day"] for phase in generated.json()["roadmap"]] == [1, 8, 15]
        assert client.get(url, cookies=owner).json() == generated.json()
    finally:
        client.portal.call(sdk.aio.aclose)
        sdk.close()


def test_mentor_minimizes_context_and_handles_provider_errors(api, evaluation, monkeypatch):
    client, factory = api
    first = signup(client, "first@example.com")
    second = signup(client, "second@example.com")
    client.put("/api/profile", cookies=first, json={"field_id": "cybersecurity", "interests": "Python"})
    with factory() as db:
        evaluation.summary = "private quotation from CV"
        record = history.save_record(db, "user-1", "evaluation", "private.pdf", evaluation,
                                     field_id="cybersecurity")
        saved_plan = plan_payload("day", (1, 8, 15))
        saved_plan["foundation"]["tasks"][0]["title"] = "private roadmap text"
        db.add(RoadmapRecord(client_id="user-1", evaluation_id=record,
                             llm_json=json.dumps(saved_plan)))
        db.commit()
    generate = AsyncMock(return_value=MentorReply(answer="Python ilə başla."))
    monkeypatch.setattr(mentor, "generate_structured", generate)
    query = {"question": "Nəyi öyrənim?", "history": [{"question": "Salam", "answer": "Salam!"}]}
    assert client.post("/api/mentor", cookies=second, json={**query, "evaluation_id": record}).status_code == 404
    assert client.post("/api/mentor", cookies=first, json=query).json()["answer"] == "Python ilə başla."
    generate.assert_awaited_once()
    task, raw = generate.call_args.args
    context = json.loads(raw)
    assert task.schema is MentorReply
    assert context["context"]["profile"]["interests"] == "Python"
    assert context["context"]["evaluation"]["field"] == evaluation.field_name
    assert context["context"]["plan"]["phases"][0]["next_period"] == 1
    assert context["history"] == []
    assert client.get("/api/mentor/history", cookies=first).json() == [
        {"question": query["question"], "answer": "Python ilə başla."},
    ]
    assert client.get("/api/mentor/history", cookies=second).json() == []
    assert all(value not in raw for value in ("private quotation", "private roadmap text", "private.pdf", "first@example.com"))
    generate.side_effect = ai_analyzer.AIAnalysisError("AI əlçatan deyil.", 503)
    assert client.post("/api/mentor", cookies=first, json=query).status_code == 503
    assert json.loads(generate.call_args.args[1])["history"] == [
        {"question": query["question"], "answer": "Python ilə başla."},
    ]
    assert client.post("/api/mentor", cookies=first, json={"question": " "}).status_code == 422


def test_mentor_keeps_profile_target_distinct_from_an_explicit_cv(api, evaluation, monkeypatch):
    from app.services.matcher import ROLES

    client, factory = api
    owner = signup(client, "changed-specialty@example.test")
    assert client.put("/api/profile", cookies=owner, json={"field_id": "frontend"}).status_code == 200
    with factory() as db:
        record = history.save_record(db, "user-1", "evaluation", "fixture.pdf", evaluation)
    reply = AsyncMock(return_value=MentorReply(answer="Frontend üzrə bir nümunə hazırla."))
    monkeypatch.setattr(mentor, "generate_structured", reply)
    response = client.post("/api/mentor", cookies=owner, json={"question": "Nədən başlayım?", "evaluation_id": record})
    assert response.status_code == 200
    context = json.loads(reply.await_args.args[1])["context"]
    assert context["profile"]["field"] == ROLES["frontend"]["name"]
    assert context["profile"]["required_skills"] == ROLES["frontend"]["required_skills"]
    assert context["evaluation"]["field"] == ROLES["cybersecurity"]["name"]


def test_request_limits_and_origin(api):
    client, _ = api
    assert client.post("/api/auth/login", headers={"Origin": "https://other.example"}, json={}).status_code == 403
    for _ in range(12):
        assert client.post("/api/auth/login", json={}).status_code == 422
    response = client.post("/api/auth/login", json={})
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    for _ in range(10):
        assert client.post("/api/mentor", json={"question": "Salam"}).status_code == 401
    assert client.post("/api/mentor", json={"question": "Salam"}).status_code == 429


def test_dizayn_site_is_served(api):
    client, _ = api
    page = client.get("/dizayn/")
    assert page.status_code == 200
    assert "Karyera Mentoru" in page.text
    assert client.get("/dizayn/js/script.js").status_code == 200
    assert client.get("/dizayn/css/style.css").status_code == 200
    legal = client.get("/dizayn/legal.html")
    assert legal.status_code == 200 and 'id="privacy"' in legal.text and 'id="terms"' in legal.text


def test_pdf_upload_and_validation(api, pdf_bytes):
    client, _ = api
    cookies = signup(client, "first@example.com")
    response = client.post("/api/cv/upload", cookies=cookies, data={"consent": "true"}, files={"file": ("cv.pdf", pdf_bytes)})
    assert response.status_code == 200
    assert response.json()["text"] == "Skills: Python Linux"
    for name, data, status in [("cv.txt", pdf_bytes, 400), ("cv.pdf", b"fake", 400),
                               ("cv.pdf", b"%PDF broken", 422)]:
        assert client.post("/api/cv/upload", cookies=cookies, data={"consent": "true"}, files={"file": (name, data)}).status_code == status


def test_authentication_and_logout(api):
    client, _ = api
    assert client.get("/api/auth/me").status_code == 401
    cookies = signup(client, "first@example.com")
    assert client.get("/api/auth/me", cookies=cookies).json()["email"] == "first@example.com"
    assert client.post("/api/auth/signup", json={"email": "first@example.com", "password": "long-test-password", "first_name": "Tahir", "last_name": "Məmmədov", "specialty_id": "cybersecurity", "consent": True}).status_code == 409
    assert client.post("/api/auth/login", json={"email": "first@example.com", "password": "incorrect-pass"}).status_code == 401
    assert client.post("/api/auth/logout", cookies=cookies).status_code == 200
    client.cookies.clear()
    assert client.get("/api/auth/me", cookies=cookies).status_code == 401
    verify_login(client, {"email": "FIRST@example.com", "password": "long-test-password"})


def test_pdf_read_is_bounded(monkeypatch):
    monkeypatch.setattr(cv.settings, "max_upload_mb", 1)
    file = AsyncMock()
    file.filename = "large.pdf"
    file.read.return_value = b"x" * (1024 * 1024 + 1)
    with pytest.raises(cv.HTTPException) as exc:
        asyncio.run(cv.read_pdf(file))
    assert exc.value.status_code == 413
    file.read.assert_awaited_once_with(1024 * 1024 + 1)


@pytest.mark.parametrize("path", ["/api/cv/analyze", "/api/match/analyze", "/api/evaluate"])
def test_missing_api_key_preserves_actionable_error(api, pdf_bytes, monkeypatch, path):
    monkeypatch.setattr(ai_analyzer, "_client", None)
    monkeypatch.setattr(ai_analyzer.settings, "gemini_api_key", "")
    client, _ = api
    cookies = signup(client, "first@example.com")
    response = client.post(path, cookies=cookies,
                           data={"consent": "true", "field_id": "cybersecurity"}, files={"file": ("cv.pdf", pdf_bytes)})
    assert response.status_code == 500
    assert response.json() == {"detail": "GEMINI_API_KEY təyin olunmayıb."}
    assert client.get("/api/history", cookies=cookies).json() == []


@pytest.mark.parametrize("path", ["/api/match/analyze", "/api/evaluate"])
def test_specialty_validation_precedes_pdf_parsing_for_authenticated_requests(api, path):
    client, _ = api
    upload = {"data": {"consent": "true", "field_id": "unknown"}, "files": {"file": ("not-a-cv.txt", b"synthetic")}}
    assert client.post(path, **upload).status_code == 401
    cookies = signup(client, "invalid-specialty@example.com")
    rejected = client.post(path, cookies=cookies, **upload)
    assert rejected.status_code == 400
    assert rejected.json() == {"detail": "Naməlum ixtisas. Siyahıdan ixtisas seç."}


def test_evaluation_id_cache_and_client_isolation(api, pdf_bytes, evaluation, monkeypatch):
    generate = AsyncMock(return_value=evaluation)
    monkeypatch.setattr(evaluate, "evaluate_cv", generate)
    client, _ = api
    first_cookie = signup(client, "first@example.com")
    second_cookie = signup(client, "second@example.com")
    payload = {"data": {"consent": "true", "field_id": "cybersecurity"}, "files": {"file": ("cv.pdf", pdf_bytes)}}
    first = client.post("/api/evaluate", cookies=first_cookie, **payload)
    second = client.post("/api/evaluate", cookies=second_cookie, **payload)
    assert first.status_code == second.status_code == 200
    first_id = first.json()["evaluation_id"]
    second_id = second.json()["evaluation_id"]
    assert isinstance(first_id, int) and first_id != second_id
    assert generate.await_count == 2
    assert client.post("/api/evaluate", cookies=first_cookie, **payload).status_code == 200
    assert generate.await_count == 2
    assert client.get(f"/api/history/{first_id}", cookies=first_cookie).status_code == 200
    assert client.get(f"/api/history/{first_id}", cookies=second_cookie).status_code == 404
    assert client.get(f"/api/roadmap/{first_id}", cookies=second_cookie).status_code == 404
    assert client.delete(f"/api/history/{first_id}", cookies=second_cookie).status_code == 404
    client.cookies.clear()
    assert client.get("/api/history").status_code == 401


def test_delete_and_retention_remove_dependent_plans(api, evaluation, monkeypatch):
    client, factory = api
    first_cookie = signup(client, "first@example.com")
    signup(client, "second@example.com")
    with factory() as db:
        first_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        other_id = history.save_record(db, "user-2", "evaluation", "cv.pdf", evaluation)
        db.add_all([RoadmapRecord(client_id="user-1", evaluation_id=first_id, llm_json="{}"),
                    RoadmapRecord(client_id="user-2", evaluation_id=other_id, llm_json="{}")])
        db.commit()
    assert client.delete(f"/api/history/{first_id}", cookies=first_cookie).status_code == 200
    with factory() as db:
        assert [r.evaluation_id for r in db.scalars(select(RoadmapRecord))] == [other_id]
        keep_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        db.add(RoadmapRecord(client_id="user-1", evaluation_id=keep_id, llm_json="{}"))
        db.commit()
        monkeypatch.setattr(history, "MAX_PER_CLIENT", 1)
        newest_id = history.save_record(db, "user-1", "evaluation", "cv.pdf", evaluation)
        assert db.get(AnalysisRecord, keep_id) is None
        assert db.get(AnalysisRecord, newest_id) is not None
        assert [r.evaluation_id for r in db.scalars(select(RoadmapRecord))] == [other_id]


def test_bulk_history_delete_is_atomic_and_only_removes_owned_evaluations(api, evaluation):
    client, factory = api
    endpoint = "/api/history/bulk-delete"
    assert client.post(endpoint, json={"ids": [1]}).status_code == 401
    owner = signup(client, "bulk-owner@example.com")
    other = signup(client, "bulk-other@example.com")
    with factory() as db:
        first = history.save_record(db, "user-1", "evaluation", "first.pdf", evaluation, cache_key="a")
        second = history.save_record(db, "user-1", "evaluation", "second.pdf", evaluation, cache_key="b")
        untouched = history.save_record(db, "user-2", "evaluation", "other.pdf", evaluation, cache_key="c")
        match = history.save_record(db, "user-1", "match", "match.pdf", evaluation)
        for ownership, entry, key in (("user-1", first, "a"), ("user-1", second, "b"), ("user-2", untouched, "c")):
            plan = RoadmapRecord(client_id=ownership, evaluation_id=entry, llm_json="{}")
            db.add_all([plan, EvaluationCache(key=key, result_json="{}")])
            db.flush()
            db.add(RoadmapCompletion(roadmap_id=plan.id, task_id="task-0"))
        db.commit()

    for ids in ([], [0], [first, first], [str(first)], list(range(1, 52))):
        assert client.post(endpoint, cookies=owner, json={"ids": ids}).status_code == 422
    for invalid in (untouched, match, 9999):
        assert client.post(endpoint, cookies=owner, json={"ids": [first, invalid]}).status_code == 404
    assert client.post(endpoint, cookies=other, json={"ids": [first]}).status_code == 404
    assert client.post(endpoint, cookies=owner, json={"ids": [first, second]},
                       headers={"Origin": "https://elsewhere.test"}).status_code == 403
    with factory() as db:
        assert len(db.scalars(select(RoadmapRecord.id)).all()) == 3
        assert len(db.scalars(select(RoadmapCompletion.task_id)).all()) == 3
        assert db.scalars(select(EvaluationCache.key).order_by(EvaluationCache.key)).all() == ["a", "b", "c"]
        assert db.get(AnalysisRecord, first) is not None

    response = client.post(endpoint, cookies=owner, json={"ids": [second, first]})
    assert response.status_code == 200 and response.json() == {"deleted": [second, first]}
    with factory() as db:
        assert set(db.scalars(select(AnalysisRecord.id))) == {untouched, match}
        remaining = db.scalars(select(RoadmapRecord)).one()
        assert remaining.evaluation_id == untouched
        assert db.scalars(select(RoadmapCompletion.roadmap_id)).all() == [remaining.id]
        assert db.scalars(select(EvaluationCache.key)).all() == ["c"]


def test_history_projects_summaries_and_filters_before_limiting(api, evaluation):
    client, factory = api
    first = signup(client, "first@example.com")
    second = signup(client, "second@example.com")
    with factory() as db:
        own_id = history.save_record(db, "user-1", "evaluation", "fictional.pdf", evaluation)
        other_id = history.save_record(db, "user-2", "evaluation", "other.pdf", evaluation)
        db.add_all(AnalysisRecord(client_id="user-1", kind="match", filename=f"{n}.pdf",
                                  result_json='{"large":"' + ("x" * 4096) + '"}')
                   for n in range(20))
        db.commit()

    statements = []
    engine = factory.kw["bind"]

    def sql(conn, cursor, statement, parameters, context, executemany):
        if "FROM analyses" in statement:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", sql)
    try:
        unfiltered = client.get("/api/history", cookies=first).json()
        filtered = client.get("/api/history?kind=evaluation", cookies=first).json()
        other = client.get("/api/history?kind=evaluation", cookies=second).json()
    finally:
        event.remove(engine, "before_cursor_execute", sql)
    assert len(statements) == 3 and all("result_json" not in statement for statement in statements)
    assert len(unfiltered) == 21 and unfiltered[-1]["id"] == own_id
    assert [row["id"] for row in filtered] == [own_id]
    assert [row["id"] for row in other] == [other_id]
    assert client.get(f"/api/history/{own_id}", cookies=first).json()["result"] == evaluation.model_dump()


def test_edit_saved_analysis_metadata_without_mutating_result_or_filename(api, evaluation):
    client, factory = api
    unauthenticated = client.patch("/api/history/1", json={"favorite": True})
    assert unauthenticated.status_code == 401
    owner = signup(client, "metadata-owner@example.com")
    other = signup(client, "metadata-other@example.com")
    with factory() as db:
        record_id = history.save_record(db, "user-1", "evaluation", "original.pdf", evaluation)
        match_id = history.save_record(db, "user-1", "match", "match.pdf", evaluation)
    path = f"/api/history/{record_id}"
    assert client.patch(path, cookies=other, json={"title": "Other"}).status_code == 404
    assert client.patch(f"/api/history/{match_id}", cookies=owner, json={"favorite": True}).status_code == 404
    for value in ({"title": "x" * 101}, {"title": "  "}, {"favorite": None}, {"favorite": "true"},
                  {"filename": "changed.pdf"}, {}):
        assert client.patch(path, cookies=owner, json=value).status_code == 422

    changed = client.patch(path, cookies=owner, json={"title": "  İnkişaf planı  ", "favorite": True})
    assert changed.status_code == 200
    assert changed.json()["title"] == "İnkişaf planı" and changed.json()["favorite"] is True
    listed = client.get("/api/history?kind=evaluation", cookies=owner).json()
    assert listed == [changed.json()]
    unchanged = client.get(path, cookies=owner).json()
    assert unchanged["filename"] == "original.pdf"
    assert unchanged["result"] == evaluation.model_dump()
    assert client.patch(path, cookies=owner, json={"title": None}).json()["favorite"] is True
    final = client.patch(path, cookies=owner, json={"favorite": False}).json()
    assert final["title"] is None and final["favorite"] is False


def test_signup_rules_match_the_site(api):
    client, _ = api
    base = {"email": "rules@example.com", "first_name": "Tahir", "last_name": "Məmmədov", "specialty_id": "cybersecurity", "consent": True}
    short = client.post("/api/auth/signup", json={**base, "password": "1234567"})
    assert short.status_code == 422
    assert client.post("/api/auth/signup", json={**base, "password": "12345678", "consent": False}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "password": "12345678", "specialty_id": "nope"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "password": "12345678", "first_name": "T"}).status_code == 422
    created = client.post("/api/auth/signup", json={**base, "password": "12345678"})
    assert created.status_code == 201
    assert created.json()["first_name"] == "Tahir" and created.json()["specialty_id"] == "cybersecurity"


def test_profile_update(api):
    client, _ = api
    cookies = signup(client, "profile@example.com")
    updated = client.patch("/api/auth/me", cookies=cookies, json={"first_name": "Aysel", "specialty_id": "maliyye"})
    assert updated.status_code == 200
    assert updated.json()["first_name"] == "Aysel" and updated.json()["last_name"] == "Məmmədov"
    assert client.patch("/api/auth/me", cookies=cookies, json={"specialty_id": "nope"}).status_code == 422


def test_legacy_account_with_empty_profile_can_fill_it_and_keeps_it(api):
    client, factory = api
    cookies = signup(client, "legacy@example.com")
    with factory() as db:
        db.delete(db.get(UserProfile, 1))
        db.commit()
    assert client.get("/api/auth/me", cookies=cookies).json() == {
        "id": 1, "email": "legacy@example.com", "first_name": "", "last_name": "", "specialty_id": ""}
    filled = client.patch("/api/auth/me", cookies=cookies,
                          json={"first_name": "Tahir", "last_name": "Məmmədov", "specialty_id": "frontend"})
    assert filled.status_code == 200
    # A later request (a page reload in either frontend) reads the same values
    assert client.get("/api/auth/me", cookies=cookies).json() == filled.json()
    assert filled.json()["specialty_id"] == "frontend"
    profile = client.get("/api/profile", cookies=cookies).json()
    assert (profile["name"], profile["surname"], profile["field_id"]) == ("Tahir", "Məmmədov", "frontend")


def test_specialties_match_the_site(api):
    client, _ = api
    fields = client.get("/api/match/fields").json()
    assert len(fields) == 122
    assert len({f["group"] for f in fields}) == 7
    by_id = {f["id"]: f for f in fields}
    assert by_id["frontend"]["name"] == "Frontend proqramlaşdırma"
    assert by_id["cybersecurity"]["name"] == "İnformasiya təhlükəsizliyi"
    assert by_id["data_science"]["name"] == "Data analitika"
    assert by_id["fizika_muellimliyi"]["role"] == "Fizika müəllimi"

@pytest.mark.parametrize("path", ["/api/cv/upload", "/api/cv/analyze", "/api/match/analyze", "/api/evaluate"])
@pytest.mark.parametrize("consent", [None, "false"])
def test_cv_consent_is_required_before_processing(api, monkeypatch, path, consent):
    client, _ = api
    owner = signup(client, "consent@example.com")
    data = {"field_id": "cybersecurity"}
    if consent is not None:
        data["consent"] = consent
    response = client.post(path, cookies=owner, data=data, files={"file": ("invalid.txt", b"synthetic")})
    assert response.status_code == 422
    assert "razılıq" in response.json()["detail"]
    assert client.get("/api/history", cookies=owner).json() == []


def test_delete_evaluation_invalidates_only_own_cache(api, pdf_bytes, evaluation, monkeypatch):
    from app.db.db_models import EvaluationCache
    generate = AsyncMock(return_value=evaluation)
    monkeypatch.setattr(evaluate, "evaluate_cv", generate)
    client, factory = api
    first = signup(client, "delete-cache@example.com")
    second = signup(client, "other-cache@example.com")
    payload = {"data": {"field_id": "cybersecurity", "consent": "true"}, "files": {"file": ("cv.pdf", pdf_bytes)}}
    one = client.post("/api/evaluate", cookies=first, **payload).json()["evaluation_id"]
    two = client.post("/api/evaluate", cookies=second, **payload).json()["evaluation_id"]
    with factory() as db:
        a, b = db.get(AnalysisRecord, one), db.get(AnalysisRecord, two)
        assert a.consent_version and a.cache_key != b.cache_key
        first_key, second_key = a.cache_key, b.cache_key
    assert client.delete(f"/api/history/{one}", cookies=second).status_code == 404
    assert client.delete(f"/api/history/{one}", cookies=first).status_code == 200
    with factory() as db:
        assert db.get(EvaluationCache, first_key) is None
        assert db.get(EvaluationCache, second_key) is not None
    assert client.post("/api/evaluate", cookies=first, **payload).status_code == 200
    assert generate.await_count == 3


def test_history_returns_progress_for_each_saved_plan(api, evaluation):
    client, factory = api
    owner = signup(client, "plan-history@example.com")
    with factory() as db:
        ids = [history.save_record(db, "user-1", "evaluation", f"{i}.pdf", evaluation)
               for i in range(2)]
        for record_id in ids:
            plan = RoadmapRecord(client_id="user-1", evaluation_id=record_id,
                                 llm_json=json.dumps(plan_payload("day", (1, 8, 15))))
            db.add(plan)
            db.flush()
            db.add(RoadmapCompletion(roadmap_id=plan.id, task_id="foundation-0"))
        db.commit()
    rows = client.get("/api/history?kind=evaluation", cookies=owner).json()
    assert {row["id"] for row in rows} == set(ids)
    assert all(row["plan_progress"] == {"days":21,"total":3,"done":1,"percent":33} for row in rows)
