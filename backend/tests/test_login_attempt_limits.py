from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.services import login_otp, request_limits
from test_account_otp import CREDENTIALS, SIGNUP, database_client


def test_login_budget_is_shared_across_ips_and_keeps_recovery_available(tmp_path, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_limits, "monotonic", lambda: now[0])
    reset_mail = Mock()
    monkeypatch.setattr(login_otp, "send_reset_code", reset_mail)

    with database_client(tmp_path / "attempts.sqlite") as (first, _):
        assert first.post("/api/auth/signup", json=SIGNUP).status_code == 201
        first.app.state.request_limits.login_attempts = request_limits.LoginAttemptLimits(limit=2)
        second = TestClient(first.app, base_url="https://testserver", client=("192.0.2.15", 50100))
        try:
            unknown = "unknown@example.test"
            blocked = []
            for email in (CREDENTIALS["email"], unknown):
                for client, typed in ((first, f"  {email.upper()}  "), (second, email)):
                    assert client.post("/api/auth/login", json={"email": typed, "password": "incorrect"}).status_code == 401
                response = first.post("/api/auth/login", json={"email": email, "password": "incorrect"})
                blocked.append((response.status_code, response.headers["Retry-After"], response.json()))
            assert blocked[0] == blocked[1]
            assert blocked[0][:2] == (429, "120")

            response = second.post("/api/auth/password/request", json={"email": CREDENTIALS["email"]})
            assert response.status_code == 202
            reset_mail.assert_called_once()

            now[0] += 119
            assert second.post("/api/auth/login", json=CREDENTIALS).headers["Retry-After"] == "1"
            now[0] += 1
            assert second.post("/api/auth/login", json=CREDENTIALS).status_code == 202
            for _ in range(2):
                assert second.post("/api/auth/login", json={**CREDENTIALS, "password": "incorrect"}).status_code == 401
            assert second.post("/api/auth/login", json=CREDENTIALS).status_code == 429
        finally:
            second.close()


def test_attempt_limit_is_atomic_and_reclaims_expired_entries(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(request_limits, "monotonic", lambda: now[0])
    limits = request_limits.LoginAttemptLimits(limit=2, window=10, capacity=1)

    def reserve(email):
        try:
            limits.reserve(email)
        except HTTPException as error:
            return error.status_code
        return 200

    with ThreadPoolExecutor(max_workers=4) as workers:
        assert sorted(workers.map(reserve, ["synthetic@example.test"] * 4)) == [200, 200, 429, 429]
    assert reserve("another@example.test") == 503
    now[0] += 10
    assert reserve("another@example.test") == 200
