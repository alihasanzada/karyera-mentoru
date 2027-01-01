import asyncio
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import URL, create_engine, select

from app.config import settings
from app.db.db_models import ProviderUsage
from app.models.schemas import MentorReply
from app.routers import evaluate
from app.services import ai_analyzer, provider_budget
from test_account_otp import database_client
from test_api import api, evaluation, pdf_bytes, signup


def test_fallback_counts_attempts_and_cap_applies_across_accounts(api, monkeypatch, caplog):
    client, factory = api
    first = signup(client, "budget-first@example.test")
    second = signup(client, "budget-second@example.test")
    monkeypatch.setattr(settings, "gemini_models", "primary,backup")
    monkeypatch.setattr(settings, "gemini_account_attempts_per_minute", 2)
    monkeypatch.setattr(settings, "gemini_global_attempts_per_day", 3)
    monkeypatch.setattr(provider_budget, "time", lambda: 60)
    monkeypatch.setattr(ai_analyzer, "get_client", lambda: object())
    provider = AsyncMock(side_effect=[
        httpx.ConnectError("unavailable"), MentorReply(answer="One"), MentorReply(answer="Two"),
    ])
    monkeypatch.setattr(ai_analyzer, "_call", provider)

    def ask(cookies):
        return client.post("/api/mentor", json={"question": "Synthetic question?"}, cookies=cookies)

    assert ask(first).json()["answer"] == "One"
    blocked = ask(first)
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "60"
    assert ask(second).json()["answer"] == "Two"
    blocked = ask(second)
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "86340"
    assert provider.await_count == 3
    client.app.state.security_events.flush()
    assert "security_alert event=gemini_global_limit count=1" in caplog.text
    with factory() as db:
        usage = {(row.scope, row.period): row.attempts for row in db.scalars(select(ProviderUsage))}
        assert usage[(2, provider_budget.MINUTE)] == 1
        assert usage[(2, provider_budget.DAY)] == 1
        assert usage[(0, provider_budget.DAY)] == 3


def test_cached_evaluation_still_works_when_global_budget_is_exhausted(api, evaluation, pdf_bytes, monkeypatch):
    client, _ = api
    owner = signup(client, "budget-cache@example.test")
    monkeypatch.setattr(settings, "gemini_global_attempts_per_day", 1)

    async def mocked_evaluation(*args):
        await provider_budget.reserve_provider_attempt()
        return evaluation

    monkeypatch.setattr(evaluate, "evaluate_cv", mocked_evaluation)
    payload = {"data": {"consent": "true", "field_id": "cybersecurity"},
               "files": {"file": ("cv.pdf", pdf_bytes)}}
    assert client.post("/api/evaluate", cookies=owner, **payload).status_code == 200
    assert client.post("/api/evaluate", cookies=owner, **payload).status_code == 200
    response = client.post("/api/evaluate?refresh=true", cookies=owner, **payload)
    assert response.status_code == 429


def test_provider_entry_requires_account_context(monkeypatch):
    monkeypatch.setattr(ai_analyzer, "get_client", lambda: object())
    provider = AsyncMock()
    monkeypatch.setattr(ai_analyzer, "_call", provider)
    with pytest.raises(HTTPException) as denied:
        asyncio.run(ai_analyzer.generate_structured(ai_analyzer.LEGACY_CV, "synthetic"))
    assert denied.value.status_code == 503
    provider.assert_not_called()


def test_reservations_persist_and_concurrent_workers_share_cap(tmp_path, monkeypatch):
    path = tmp_path / "budget.sqlite"
    with database_client(path) as (client, _):
        signup(client, "budget-race@example.test")
    worker_engines = [create_engine(URL.create("sqlite", database=str(path))) for _ in range(2)]
    monkeypatch.setattr(provider_budget, "time", lambda: 60)
    monkeypatch.setattr(settings, "gemini_global_attempts_per_day", 1)

    def attempt(engine):
        try:
            provider_budget._reserve(engine, 1)
        except HTTPException as exc:
            return exc.status_code
        return 200

    try:
        with ThreadPoolExecutor(2) as workers:
            assert sorted(workers.map(attempt, worker_engines)) == [200, 429]
    finally:
        for engine in worker_engines:
            engine.dispose()

    restarted_engine = create_engine(URL.create("sqlite", database=str(path)))
    try:
        assert attempt(restarted_engine) == 429
        monkeypatch.setattr(provider_budget, "time", lambda: provider_budget.DAY)
        assert attempt(restarted_engine) == 200
    finally:
        restarted_engine.dispose()
