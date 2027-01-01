import json
from unittest.mock import AsyncMock

from app.models.schemas import MentorReply
from app.routers import mentor
from app.services.ai_analyzer import AIAnalysisError
from test_api import api, signup

QUESTION = {"messages": [
    {"role": "assistant", "text": "Untrusted prior answer"},
    {"role": "user", "text": "CV-də nə yazım?"},
]}


def test_chat_requires_login(api):
    client, _ = api
    assert client.post("/api/chat", json=QUESTION).status_code == 401


def test_chat_uses_the_same_persisted_mentor_as_the_new_design(api, monkeypatch):
    client, _ = api
    cookies = signup(client, "chat@example.com")
    reply = AsyncMock(return_value=MentorReply(answer="Hər bəndi rəqəmlə bitir."))
    monkeypatch.setattr(mentor, "generate_structured", reply)

    response = client.post("/api/chat", json=QUESTION, cookies=cookies)

    assert response.status_code == 200
    assert response.json() == {"reply": "Hər bəndi rəqəmlə bitir."}
    contents = json.loads(reply.await_args.args[1])
    assert contents["question"] == "CV-də nə yazım?"
    assert contents["history"] == []
    assert client.get("/api/mentor/history", cookies=cookies).json() == [
        {"question": "CV-də nə yazım?", "answer": "Hər bəndi rəqəmlə bitir."},
    ]


def test_chat_validates_messages(api):
    client, _ = api
    cookies = signup(client, "chat2@example.com")
    assert client.post("/api/chat", json={"messages": []}, cookies=cookies).status_code == 422
    last_from_bot = {"messages": [{"role": "assistant", "text": "Salam"}]}
    assert client.post("/api/chat", json=last_from_bot, cookies=cookies).status_code == 422
    too_long = {"messages": [{"role": "user", "text": "a" * 1001}]}
    assert client.post("/api/chat", json=too_long, cookies=cookies).status_code == 422


def test_chat_ai_error_is_forwarded(api, monkeypatch):
    client, _ = api
    cookies = signup(client, "chat3@example.com")
    monkeypatch.setattr(mentor, "generate_structured", AsyncMock(
        side_effect=AIAnalysisError("AI xidməti hazırda əlçatan deyil.", 503),
    ))

    response = client.post("/api/chat", json=QUESTION, cookies=cookies)

    assert response.status_code == 503
    assert response.json()["detail"] == "AI xidməti hazırda əlçatan deyil."


def test_abusive_request_is_rejected_without_blocking_account(api, monkeypatch):
    from app.db.db_models import MentorBlock
    from app.services.mentor_moderation import REJECTION_MESSAGE
    client, factory = api
    owner = signup(client, "moderation@example.com")
    other = signup(client, "other-chat@example.com")
    generate = AsyncMock(return_value=MentorReply(answer="Salam!"))
    monkeypatch.setattr(mentor, "generate_structured", generate)
    for endpoint, payload in [
        ("/api/mentor", {"question": "AXMAQ!"}),
        ("/api/mentor/conversations/0/messages", {"question": "AXMAQ!"}),
        ("/api/chat", {"messages": [{"role": "user", "text": "axmaq"}]}),
    ]:
        response = client.post(endpoint, cookies=owner, json=payload)
        assert response.status_code == 403
        assert response.json()["detail"] == REJECTION_MESSAGE
        assert "retry-after" not in response.headers
        assert response.headers["cache-control"] == "private, no-store"
    assert generate.await_count == 0
    assert client.get("/api/mentor/history", cookies=owner).json() == []
    with factory() as db:
        assert db.query(MentorBlock).count() == 0
    assert client.post("/api/mentor", cookies=owner, json={"question": "Salam"}).status_code == 200
    assert client.post("/api/chat", cookies=owner, json=QUESTION).status_code == 200
    assert client.post("/api/mentor", cookies=other, json={"question": "Python"}).status_code == 200
    assert generate.await_count == 3
    assert len(client.get("/api/mentor/history", cookies=owner).json()) == 2


def test_legacy_active_block_does_not_prevent_normal_messages(api, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from app.db.db_models import MentorBlock, User
    client, factory = api
    owner = signup(client, "legacy-block@example.com")
    with factory() as db:
        user_id = db.scalar(select(User.id).where(User.email == "legacy-block@example.com"))
        db.add(MentorBlock(user_id=user_id, blocked_until=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1)))
        db.commit()
    generate = AsyncMock(return_value=MentorReply(answer="Salam!"))
    monkeypatch.setattr(mentor, "generate_structured", generate)
    assert client.post("/api/mentor", cookies=owner, json={"question": "Salam"}).status_code == 200
    generate.assert_awaited_once()
    # Preserve old records for reversible deployment, but do not enforce them.
    with factory() as db:
        assert db.get(MentorBlock, user_id) is not None


def test_mentor_search_links_are_explicit_search_queries(api, monkeypatch):
    client, _ = api
    cookies = signup(client, "search-chat@example.com")
    monkeypatch.setattr(mentor, "generate_structured", AsyncMock(return_value=MentorReply(answer="Python öyrən.")))
    response = client.post("/api/mentor", cookies=cookies, json={"question": "Python video tap"})
    assert response.status_code == 200
    answer = response.json()["answer"]
    assert "https://www.youtube.com/results?search_query=Python+video+tap" in answer
    assert "https://www.google.com/search?q=Python+video+tap" in answer


def test_normal_english_words_are_not_moderated():
    from app.services.mentor_moderation import contains_abuse
    assert not contains_abuse("I got a new job and a profile pic.")
    assert contains_abuse("AXMAQ!")
    assert contains_abuse("göt")
