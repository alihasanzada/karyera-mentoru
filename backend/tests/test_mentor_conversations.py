import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.db.db_models import MentorConversation, MentorMessage, MentorMessageMeta, SupportRequest
from app.models.schemas import MentorReply
from app.routers import mentor
from app.services.ai_analyzer import AIAnalysisError
from app.services.history import save_record
from test_api import api, evaluation, signup

PATH = "/api/mentor/conversations"


def create(client, cookies, title):
    response = client.post(PATH, cookies=cookies, json={"title": title})
    assert response.status_code == 201, response.text
    return PATH + "/" + str(response.json()["id"])


def send(client, cookies, thread, question):
    return client.post(f"{thread}/messages", cookies=cookies, json={"question": question})


def test_named_conversations_preserve_legacy_chat_and_isolate_search_and_context(api, monkeypatch):
    client, factory = api
    owner = signup(client, "mentor-threads@example.com")
    other = signup(client, "mentor-other@example.com")
    with factory() as db:
        db.add(MentorMessage(user_id=1, question="Imported question", answer="Imported answer"))
        db.commit()
    provider = AsyncMock(return_value=MentorReply(answer="Synthetic response"))
    monkeypatch.setattr(mentor, "generate_structured", provider)
    first = create(client, owner, "Interview notes")
    second = create(client, owner, "Career plan")
    assert client.get(first, cookies=other).status_code == 404
    assert send(client, owner, first, "Unusual keyword one").status_code == 200
    assert send(client, owner, first, "The next question").status_code == 200
    assert json.loads(provider.await_args.args[1])["history"][0]["question"] == "Unusual keyword one"
    assert send(client, owner, second, "A different conversation").status_code == 200
    assert json.loads(provider.await_args.args[1])["history"] == []
    result = client.get(PATH, cookies=owner, params={"q": "unusual keyword"}).json()
    assert [item["title"] for item in result] == ["Interview notes"]
    assert client.get(PATH, cookies=other, params={"q": "unusual keyword"}).json() == []
    assert client.get("/api/mentor/history", cookies=owner).json() == [
        {"question": "Imported question", "answer": "Imported answer"},
    ]
    renamed = client.patch(first, cookies=owner, json={"title": "Renamed thread"})
    assert renamed.json()["title"] == "Renamed thread"
    exported = client.get(first + "/export", cookies=owner).json()
    assert [item["question"] for item in exported["turns"]] == ["Unusual keyword one", "The next question"]
    account = client.get("/api/account/export", cookies=owner).json()
    assert "Renamed thread" in {item["title"] for item in account["mentor_threads"]}
    assert client.delete(first, cookies=owner).status_code == 200
    assert client.get(first, cookies=owner).status_code == 404
    assert len(client.get(second, cookies=owner).json()["turns"]) == 1


def test_mentor_cv_selection_and_context_reset_keep_saved_messages(api, evaluation, monkeypatch):
    client, factory = api
    owner = signup(client, "mentor-context-owner@example.com")
    other = signup(client, "mentor-context-other@example.com")
    with factory() as db:
        chosen = save_record(db, "user-1", "evaluation", "chosen.pdf", evaluation, field_id="cybersecurity")
        forbidden = save_record(db, "user-2", "evaluation", "unknown.pdf", evaluation, field_id="cybersecurity")
        db.commit()
    provider = AsyncMock(return_value=MentorReply(answer="Practice on a synthetic task."))
    monkeypatch.setattr(mentor, "generate_structured", provider)
    thread = create(client, owner, "Learn")
    assert client.put(thread + "/context", cookies=owner, json={"mode": "saved", "evaluation_id": forbidden}).status_code == 404
    assert client.put(thread + "/context", cookies=owner, json={"mode": "saved", "evaluation_id": chosen}).status_code == 200
    assert send(client, owner, thread, "Check my saved result").status_code == 200
    assert "evaluation" in json.loads(provider.await_args.args[1])["context"]
    assert client.delete(thread + "/context", cookies=owner).json()["context_after"] > 0
    assert send(client, owner, thread, "A new topic").status_code == 200
    assert json.loads(provider.await_args.args[1])["history"] == []
    assert len(client.get(thread, cookies=owner).json()["turns"]) == 2
    assert client.delete(f"/api/history/{chosen}", cookies=owner).status_code == 200
    assert client.get(thread, cookies=owner).json()["mode"] == "none"
    assert send(client, owner, thread, "No CV now").status_code == 200
    assert "evaluation" not in json.loads(provider.await_args.args[1])["context"]
    assert client.get(thread + "/export", cookies=other).status_code == 404


def test_rating_report_and_regeneration_are_scoped_and_atomic(api, monkeypatch):
    client, factory = api
    owner = signup(client, "mentor-rating-owner@example.com")
    other = signup(client, "mentor-rating-other@example.com")
    provider = AsyncMock(side_effect=[
        MentorReply(answer="First mocked answer"), AIAnalysisError("Provider unavailable", 503),
        MentorReply(answer="Regenerated mocked answer"),
    ])
    monkeypatch.setattr(mentor, "generate_structured", provider)
    thread = create(client, owner, "Tasks")
    turn = send(client, owner, thread, "How do I practice?").json()
    message = f"{thread}/messages/{turn['id']}"
    assert client.put(message + "/rating", cookies=other, json={"value": "up"}).status_code == 404
    assert client.put(message + "/rating", cookies=owner, json={"value": "up"}).json()["rating"] == "up"
    for _ in range(2):
        assert client.post(message + "/report", cookies=owner, json={"reason": "This example is misleading."}).json()["reported"]
    with factory() as db:
        reports = db.scalars(select(SupportRequest)).all()
        assert len(reports) == 1 and "First mocked answer" not in reports[0].message
    assert client.post(message + "/regenerate", cookies=owner).status_code == 503
    existing = client.get(thread, cookies=owner).json()["turns"]
    assert len(existing) == 1 and existing[0]["answer"] == "First mocked answer" and existing[0]["rating"] == "up"
    regenerated = client.post(message + "/regenerate", cookies=owner).json()
    assert regenerated["answer"] == "Regenerated mocked answer"
    assert regenerated["rating"] is None and not regenerated["reported"]
    assert len(client.get(thread, cookies=owner).json()["turns"]) == 1
    assert client.delete("/api/mentor/history", cookies=owner).status_code == 200
    with factory() as db:
        assert not db.scalars(select(MentorMessageMeta)).all()
        assert not db.scalars(select(MentorConversation)).all()


def test_disconnected_client_cancels_generation(monkeypatch):
    async def check():
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def provider(*_):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        class Client:
            async def receive(self):
                await started.wait()
                return {"type": "http.disconnect"}

        monkeypatch.setattr(mentor, "generate_structured", provider)
        with pytest.raises(HTTPException) as error:
            await mentor._generate("synthetic", Client())
        assert error.value.status_code == 499
        assert stopped.is_set()

    asyncio.run(check())
