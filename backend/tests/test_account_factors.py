from types import SimpleNamespace

from cryptography.fernet import Fernet
import pyotp
from sqlalchemy import select

from app.config import settings
from app.db.db_models import AuthenticatorFactor, AuthenticatorTicket, BackupCode, PasskeyCredential
from app.routers import auth_passkeys
from app.services import authenticator, login_otp
from test_account_otp import SIGNUP, database_client

PASSWORD = {"password": SIGNUP["password"]}
LOGIN = {**PASSWORD, "email": SIGNUP["email"]}
FACTOR = "/api/auth/authenticator"


def test_authenticator_and_backup_codes_are_single_use_after_email_otp(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "authenticator_key", type(settings.authenticator_key)(Fernet.generate_key().decode()))
    monkeypatch.setattr(settings, "otp_secret", type(settings.otp_secret)("x" * 40))
    now = [1_800_000_000]
    monkeypatch.setattr(authenticator, "time", lambda: now[0])
    sent = []
    monkeypatch.setattr(login_otp, "send_login_code", lambda _email, code: sent.append(code))
    with database_client(tmp_path / "factors.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        assert client.post("/api/auth/login", json=LOGIN).status_code == 200
        secret = client.post(FACTOR + "/setup", json=PASSWORD).json()["manual_key"]
        device = pyotp.TOTP(secret)
        initial_code = device.at(now[0])
        result = client.post(FACTOR + "/enable", json={**PASSWORD, "code": initial_code})
        assert result.status_code == 200
        codes = result.json()["backup_codes"]
        assert len(set(codes)) == 8
        with factory() as db:
            saved = db.scalar(select(AuthenticatorFactor))
            assert saved.enabled and secret.encode() not in saved.encrypted_seed
            assert db.scalar(select(BackupCode.digest)) not in codes
        assert client.post("/api/auth/logout").status_code == 200

        monkeypatch.setattr(settings, "auth_mode", "email-otp")
        def primary():
            assert client.post("/api/auth/login", json=LOGIN).status_code == 202
            result = client.post("/api/auth/otp/verify", json={"code": sent[-1]})
            assert result.status_code == 202 and result.json()["authenticator_required"]
            assert client.get("/api/auth/me").status_code == 401

        primary()
        assert client.post(FACTOR + "/verify", json={"code": initial_code}).status_code == 400
        assert client.post(FACTOR + "/verify", json={"code": codes[0]}).status_code == 200
        assert client.get("/api/auth/me").status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        with factory() as db:
            assert len(db.scalars(select(BackupCode)).all()) == 7
        primary()
        assert client.post(FACTOR + "/verify", json={"code": codes[0]}).status_code == 400
        now[0] += 30
        valid = device.at(now[0])
        assert client.post(FACTOR + "/verify", json={"code": valid}).status_code == 200
        # This test compresses two separate user workflows into one IP rate window.
        client.app.state.request_limits.windows.clear()
        assert client.post(FACTOR + "/backup-codes", json={**PASSWORD, "code": valid}).status_code == 400
        now[0] += 30
        assert client.post(FACTOR + "/backup-codes", json={**PASSWORD, "code": device.at(now[0])}).status_code == 200


def test_logout_invalidates_pending_authenticator_ticket(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "authenticator_key", type(settings.authenticator_key)(Fernet.generate_key().decode()))
    with database_client(tmp_path / "cancel-factor.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        assert client.post("/api/auth/login", json=LOGIN).status_code == 200
        secret = client.post(FACTOR + "/setup", json=PASSWORD).json()["manual_key"]
        code = pyotp.TOTP(secret).now()
        assert client.post(FACTOR + "/enable", json={**PASSWORD, "code": code}).status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json=LOGIN).status_code == 202
        token = client.cookies.get(authenticator.COOKIE)
        assert token
        assert client.post("/api/auth/logout").status_code == 200
        assert client.cookies.get(authenticator.COOKIE) is None
        with factory() as db:
            assert db.scalar(select(AuthenticatorTicket)) is None
        client.cookies.set(authenticator.COOKIE, token, path="/api/auth")
        assert client.get(FACTOR + "/pending").status_code == 410


def test_passkey_ceremony_binds_browser_credential_and_services_origin(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "password")
    monkeypatch.setattr(settings, "passkey_origin", "https://testserver")
    proofs = []
    def register(**inputs):
        proofs.append(inputs)
        return SimpleNamespace(credential_id=b"synthetic-key-id", credential_public_key=b"fixture", sign_count=0)
    monkeypatch.setattr(auth_passkeys, "verify_registration_response", register)
    def authenticate(**inputs):
        proofs.append(inputs)
        return SimpleNamespace(new_sign_count=1)
    monkeypatch.setattr(auth_passkeys, "verify_authentication_response", authenticate)
    path = "https://testserver/api/auth/passkeys"
    with database_client(tmp_path / "passkeys.db") as (client, factory):
        assert client.post("/api/auth/signup", json=SIGNUP).status_code == 201
        assert client.post("/api/auth/login", json=LOGIN).status_code == 200
        assert client.get(path + "/status").json()["enabled"]
        assert client.post(path + "/register/options", json={"password": "wrong", "label": "Fixture"}).status_code == 403
        options = client.post(path + "/register/options", json={**PASSWORD, "label": "Fixture"}).json()
        assert options["authenticatorSelection"]["userVerification"] == "required"
        assert client.post(path + "/register/verify", json={"credential": {}}).status_code == 201
        assert proofs[-1]["expected_origin"] == "https://testserver" and proofs[-1]["require_user_verification"]
        assert client.post(path + "/register/verify", json={"credential": {}}).status_code == 400
        with factory() as db:
            key = db.scalar(select(PasskeyCredential))
            credential_id, stored_handle = key.credential_id, key.user_handle
        client.cookies.clear()
        monkeypatch.setattr(auth_passkeys, "parse_authentication_credential_json", lambda _: SimpleNamespace(
            id=credential_id, response=SimpleNamespace(user_handle=stored_handle),
        ))
        assert client.post(path + "/login/options").status_code == 200
        assert client.post(path + "/login/verify", json={"credential": {}}).status_code == 200
        assert client.get(path).json()[0]["label"] == "Fixture"
        assert proofs[-1]["expected_rp_id"] == "testserver" and proofs[-1]["credential_current_sign_count"] == 0
        assert client.request("DELETE", path + "/" + credential_id, json=PASSWORD).status_code == 200
