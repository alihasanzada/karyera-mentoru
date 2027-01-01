import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
from datetime import datetime, timedelta, timezone
import logging
import json

from pydantic import SecretStr

from sqlalchemy import select

from app.config import settings
from app.db.db_models import AdminAuditEvent
from app.services import admin_audit
from app.services import security_alert_delivery, security_events
from app.services.security_events import ApiAccessLogFilter, SecurityEvents
from test_account_otp import database_client
from test_api import api


def test_middleware_aggregates_only_known_outcomes(api, caplog):
    client, _ = api
    for _ in range(2):
        response = client.post("/api/auth/login", json={
            "email": "synthetic-private@example.test", "password": "synthetic-private-password",
        })
        assert response.status_code == 401
    assert client.post("/api/admin/support/summary?discard=synthetic-private").status_code == 401
    assert client.post("/api/auth/authenticator/verify", json={"code": "123456"}).status_code == 410
    assert client.post("/api/evaluate", headers={"Content-Length": "99999999"}).status_code == 413
    for _ in range(5):
        assert client.post("/api/support", json={"kind": "bug", "message": "synthetic report"}).status_code == 201
    assert client.post("/api/support", json={}).status_code == 429
    with caplog.at_level(logging.WARNING, logger="app.services.security_events"):
        client.app.state.security_events.flush()
        client.app.state.security_events.flush()
    assert [record.getMessage() for record in caplog.records if record.name == "app.services.security_events"] == [
        "security_events event=admin_denied count=1",
        "security_events event=api_body_rejected count=1",
        "security_events event=api_rate_limited count=1",
        "security_events event=factor_rejected count=1",
        "security_events event=login_rejected count=2",
    ]
    assert "synthetic-private" not in caplog.text


def test_actionable_security_alerts_are_thresholded_and_deduplicated(monkeypatch, caplog):
    now = [0]
    monkeypatch.setattr(security_events, "monotonic", lambda: now[0])
    events = SecurityEvents()

    def emitted():
        return [r.getMessage() for r in caplog.records if r.getMessage().startswith("security_alert ")]

    for minute in range(3):
        now[0] = minute * 60
        for _ in range(7):
            events.observe("POST", "/api/auth/login", 401)
        events.flush()
        assert len(emitted()) == (1 if minute == 2 else 0)

    for _ in range(5):
        events.observe("POST", "/api/admin/support/summary", 403)
    for _ in range(6):
        events.observe_gemini_limit(global_limit=False)
    events.observe_gemini_limit(global_limit=True)
    events.flush()
    events.flush()
    assert {message.split()[1] for message in emitted()} == {
        "event=login_rejected", "event=admin_denied", "event=gemini_account_limit", "event=gemini_global_limit",
    }
    assert len(emitted()) == 4
    now[0] += 5 * 60
    events.observe_gemini_limit(global_limit=True)
    events.flush()
    assert len(emitted()) == 4
    now[0] += 10 * 60
    events.observe_gemini_limit(global_limit=True)
    events.flush()
    assert emitted()[-1] == (
        "security_alert event=gemini_global_limit count=1 window_minutes=5 action=review_shared_gemini_budget"
    )
    assert len(emitted()) == 5


def test_alert_webhook_sends_fixed_json_and_does_not_follow_redirects(monkeypatch, caplog):
    url = "https://alerts.example.test/private-webhook-marker"
    monkeypatch.setattr(settings, "security_alert_webhook_url", SecretStr(url))
    connection = Mock()
    connection.getresponse.return_value = nullcontext(SimpleNamespace(status=307))
    connect = Mock(return_value=connection)
    monkeypatch.setattr(security_alert_delivery, "HTTPSConnection", connect)
    events = SecurityEvents()
    events.observe_gemini_limit(global_limit=True)
    asyncio.run(security_alert_delivery.publish_security_alerts(events))
    connect.assert_called_once_with("alerts.example.test", None, timeout=5)
    connection.request.assert_called_once()
    assert connection.request.call_args.args == ("POST", "/private-webhook-marker")
    assert json.loads(connection.request.call_args.kwargs["body"]) == {
        "event": "gemini_global_limit", "count": 1, "window_minutes": 5, "action": "review_shared_gemini_budget",
    }
    assert "security_alert_delivery_failed event=gemini_global_limit" in caplog.text
    assert "private-webhook-marker" not in caplog.text


def test_non_https_alert_webhook_is_rejected_without_dispatch(monkeypatch, caplog):
    monkeypatch.setattr(settings, "security_alert_webhook_url", SecretStr("http://alerts.example.test/private-marker"))
    connect = Mock()
    monkeypatch.setattr(security_alert_delivery, "HTTPSConnection", connect)
    events = SecurityEvents()
    events.observe_gemini_limit(global_limit=True)
    asyncio.run(security_alert_delivery.publish_security_alerts(events))
    connect.assert_not_called()
    assert "invalid_https_endpoint" in caplog.text
    assert "private-marker" not in caplog.text


def test_mentor_search_content_is_removed_from_access_logs():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', (
        "local", "GET", "/api/mentor/conversations?q=synthetic-private-query", "1.1", 200,
    ), None)
    assert ApiAccessLogFilter().filter(record)
    assert "/api/mentor/conversations" in record.getMessage()
    assert "synthetic-private-query" not in record.getMessage()


def test_admin_audit_cleanup_keeps_records_in_retention_window(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with database_client(tmp_path / "audit-retention.sqlite") as (_, factory):
        with factory.begin() as db:
            db.add_all([
                AdminAuditEvent(actor_id=1, action="support.summary.read", created_at=now - timedelta(days=10)),
                AdminAuditEvent(actor_id=2, action="support.summary.read", created_at=now - timedelta(days=2)),
            ])
        monkeypatch.setattr(settings, "admin_audit_retention_days", 7)
        monkeypatch.setattr(admin_audit, "SessionLocal", factory)
        admin_audit.purge_expired_admin_audit()
        with factory() as db:
            assert list(db.scalars(select(AdminAuditEvent.actor_id))) == [2]
