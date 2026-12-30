import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_api import api
from app.services import upload_limits


def test_browser_response_policies(api):
    client, _ = api
    page = client.get("/dizayn/")
    assert page.status_code == 200
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "form-action 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["referrer-policy"] == "no-referrer"
    for path in ("/api/profile", "/api/history", "/api/applications"):
        response = client.get(path)
        assert response.status_code == 401
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"


def test_cross_site_writes_are_rejected_before_validation(api):
    client, _ = api
    for site, expected in (("cross-site", 403), ("same-origin", 422)):
        response = client.post("/api/auth/login", json={}, headers={"Sec-Fetch-Site": site})
        assert response.status_code == expected
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/api/auth/google/status", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/evaluate/preview"),
    ("POST", "/api/cv/upload"),
    ("PUT", "/api/account/avatar"),
])
def test_oversized_upload_is_rejected_before_multipart_parsing(api, monkeypatch, method, path):
    client, _ = api
    response = client.request(method, path, headers={"Content-Length": "99999999"})
    assert response.status_code == 413
    assert response.headers["cache-control"] == "private, no-store"

    monkeypatch.setattr(upload_limits, "FORM_OVERHEAD", 0)
    monkeypatch.setattr(upload_limits, "MAX_AVATAR_BYTES", 1024 * 1024)
    monkeypatch.setattr(upload_limits.settings, "max_upload_mb", 1)
    chunk = b"x" * (600 * 1024)

    def body():
        yield b"--part\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.pdf\"\r\n\r\n"
        yield chunk
        yield chunk
        yield b"\r\n--part--\r\n"

    response = client.request(method, path, content=body(), headers={
        "Content-Type": "multipart/form-data; boundary=part",
    })
    assert response.status_code == 413
    assert response.headers["cache-control"] == "private, no-store"


def test_api_json_request_size_limit(api):
    client, _ = api
    response = client.post("/api/auth/login", json={"password": "x" * (1024 * 1024)})
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("path", "payload", "field", "error_type"), [
    ("/api/auth/signup", {"password": "short"}, "password", "string_too_short"),
    ("/api/auth/login", {"password": {"nested": "fictional-password"}}, "password", "string_type"),
    ("/api/auth/otp/verify", {"code": ["987654"]}, "code", "string_type"),
    ("/api/auth/signup", ["fictional-password", "987654"], None, "model_attributes_type"),
])
def test_validation_never_returns_submitted_input(api, caplog, path, payload, field, error_type):
    client, _ = api
    response = client.post(path, json=payload)
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    errors = response.json()["detail"]
    error = next(e for e in errors if e["loc"][-1] == (field or "body"))
    assert error["type"] == error_type
    assert error["msg"]
    assert all("input" not in entry for entry in errors)
    if error_type == "string_too_short":
        assert error["ctx"] == {"min_length": 8}
    for submitted in ("fictional-password", "987654", '"input"', '"ctx":{"error"'):
        assert submitted not in response.text
        assert submitted not in caplog.text


def test_malformed_json_does_not_echo_body(api):
    client, _ = api
    response = client.post("/api/auth/login", content='{"password": "fictional-password",',
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "json_invalid"
    assert "fictional-password" not in response.text


@pytest.mark.parametrize("args", [
    ["-c", "from app.main import app; assert app.openapi()"],
    ["-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests/test_api.py"],
])
def test_import_and_test_collection_leave_configured_database_untouched(tmp_path, args):
    path = tmp_path / "configured.sqlite"
    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-B", *args], cwd=backend, capture_output=True, text=True, timeout=60,
        env={**os.environ, "DATABASE_PATH": str(path)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not path.exists()
