from unittest.mock import Mock

import httpx
from pydantic import SecretStr
import pytest

from app.services import otp_email


@pytest.mark.parametrize(("security", "constructor", "port"), [
    ("starttls", "SMTP", 587), ("ssl", "SMTP_SSL", 465),
])
def test_tls_mail_delivery(monkeypatch, security, constructor, port):
    settings = otp_email.settings
    for name, value in {
        "smtp_host": "smtp.example.test",
        "smtp_from": "sender@example.test",
        "smtp_username": "sender@example.test",
        "smtp_password": SecretStr("fixture-only-smtp-password"),
        "smtp_security": security,
        "smtp_port": None,
    }.items():
        monkeypatch.setattr(settings, name, value)
    smtp = Mock()
    smtp.send_message.return_value = {}
    connection = Mock()
    connection.__enter__ = Mock(return_value=smtp)
    connection.__exit__ = Mock(return_value=False)
    open_connection = Mock(return_value=connection)
    monkeypatch.setattr(otp_email.smtplib, constructor, open_connection)
    other = "SMTP_SSL" if constructor == "SMTP" else "SMTP"
    monkeypatch.setattr(otp_email.smtplib, other, Mock(side_effect=AssertionError("wrong transport")))

    otp_email.send_login_code("recipient@example.test", "012345")
    assert open_connection.call_args.args == ("smtp.example.test", port)
    assert [call[0] for call in smtp.mock_calls] == (
        ["starttls", "login", "send_message"] if security == "starttls" else ["login", "send_message"]
    )
    tls = (smtp.starttls.call_args.kwargs if security == "starttls" else open_connection.call_args.kwargs)["context"]
    assert tls.check_hostname
    assert smtp.send_message.call_args.kwargs["to_addrs"] == ["recipient@example.test"]
    assert "012345" in smtp.send_message.call_args.args[0].get_content()


def test_incomplete_config_never_connects(monkeypatch):
    monkeypatch.setattr(otp_email.settings, "smtp_host", "")
    transport = Mock(side_effect=AssertionError("Unexpected SMTP connection"))
    monkeypatch.setattr(otp_email.smtplib, "SMTP", transport)
    with pytest.raises(otp_email.EmailDeliveryError):
        otp_email.send_login_code("recipient@example.test", "012345")
    transport.assert_not_called()


@pytest.fixture
def brevo_settings(monkeypatch):
    monkeypatch.setattr(otp_email.settings, "email_provider", "brevo")
    monkeypatch.setattr(otp_email.settings, "brevo_from_email", "sender@example.test")
    monkeypatch.setattr(otp_email.settings, "brevo_api_key", SecretStr("fixture-only-api-key"))


def test_brevo_separates_reset_from_login(monkeypatch, brevo_settings):
    post = Mock(return_value=httpx.Response(201))
    monkeypatch.setattr(otp_email.httpx, "post", post)
    otp_email.send_reset_code("recipient@example.test", "012345")
    message = post.call_args.kwargs["json"]
    assert "bərpa" in message["subject"]
    assert "012345" in message["textContent"]
    assert message["subject"] != otp_email.SUBJECT


def test_brevo_sends_login_code_over_https(monkeypatch, brevo_settings):
    post = Mock(return_value=httpx.Response(201))
    monkeypatch.setattr(otp_email.httpx, "post", post)

    otp_email.send_login_code("recipient@example.test", "012345")

    assert post.call_args.args == ("https://api.brevo.com/v3/smtp/email",)
    options = post.call_args.kwargs
    assert options["headers"]["api-key"] == "fixture-only-api-key"
    assert options["json"]["sender"]["email"] == "sender@example.test"
    assert options["json"]["to"] == [{"email": "recipient@example.test"}]
    assert "012345" in options["json"]["textContent"]


@pytest.mark.parametrize("failure", [401, 429, 503, httpx.ReadTimeout("fixture-only-sensitive-error")])
def test_brevo_failure_keeps_provider_details_private(monkeypatch, brevo_settings, failure):
    post = Mock(
        side_effect=failure if isinstance(failure, Exception) else None,
        return_value=httpx.Response(failure, text="fixture-only-provider-response")
        if isinstance(failure, int) else None,
    )
    monkeypatch.setattr(otp_email.httpx, "post", post)
    with pytest.raises(otp_email.EmailDeliveryError, match="^Email delivery unavailable$"):
        otp_email.send_login_code("recipient@example.test", "012345")


def test_brevo_missing_key_never_connects(monkeypatch, brevo_settings):
    monkeypatch.setattr(otp_email.settings, "brevo_api_key", SecretStr(""))
    with pytest.raises(otp_email.EmailDeliveryError):
        otp_email.send_login_code("recipient@example.test", "012345")
