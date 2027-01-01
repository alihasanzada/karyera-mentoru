from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
import smtplib
import ssl

import httpx

from app.config import settings


class EmailDeliveryError(Exception):
    pass


SUBJECT = "Karyera Mentoru giriş kodu"


def send_login_code(email: str, code: str) -> None:
    body = (
        f"Karyera Mentoru giriş kodun: {code}\n\n"
        "Kod 5 dəqiqə qüvvədədir və bir dəfə istifadə oluna bilər.\n"
        "Giriş etməyə çalışmamısansa, bu məktubu nəzərə alma."
    )
    _send(email, SUBJECT, body)


def send_reset_code(email: str, code: str) -> None:
    _send(email, "Karyera Mentoru — şifrənin bərpası",
          f"Şifrəni yeniləmək üçün kodun: {code}\n\n"
          "Kod 5 dəqiqə qüvvədədir. Bu kodu heç kimlə paylaşma. "
          "Sorğunu sən göndərməmisənsə, bu məktubu nəzərə alma.")


def send_account_code(email: str, code: str, purpose: str) -> None:
    action = "qeydiyyatı tamamlamaq" if purpose == "signup" else "yeni e-poçt ünvanını təsdiqləmək"
    _send(email, "Karyera Mentoru təsdiq kodu", f"{action.capitalize()} üçün kod: {code}\nKod 5 dəqiqə qüvvədədir.")


def notify_email_change(email: str) -> None:
    try:
        _send(email, "Karyera Mentoru hesabının e-poçtu dəyişdirildi",
              "Hesabının e-poçt ünvanı dəyişdirildi. Bu dəyişikliyi sən etməmisənsə, dəstək xidməti ilə əlaqə saxla.")
    except EmailDeliveryError:
        # A completed identity change should not be undone by a notification failure.
        pass


def _send(email: str, subject: str, body: str) -> None:
    try:
        from_email = settings.brevo_from_email if settings.email_provider == "brevo" else settings.smtp_from
        sender = Address(addr_spec=from_email)
        recipient = Address(addr_spec=email)
        if not sender.domain or not recipient.domain:
            raise ValueError("Email delivery requires complete addresses")
        if settings.email_provider == "brevo":
            _send_brevo(sender, recipient, subject, body)
        else:
            _send_smtp(sender, recipient, subject, body)
    except (OSError, ValueError, HeaderParseError, httpx.HTTPError):
        # Provider errors can include the recipient, API key, or message contents.
        raise EmailDeliveryError("Email delivery unavailable") from None


def _send_brevo(sender: Address, recipient: Address, subject: str, body: str) -> None:
    api_key = settings.brevo_api_key.get_secret_value()
    if not api_key:
        raise EmailDeliveryError("Email delivery unavailable")
    response = httpx.post(
        "https://api.brevo.com/v3/smtp/email",
        headers={"api-key": api_key},
        json={
            "sender": {"email": sender.addr_spec, "name": settings.app_name},
            "to": [{"email": recipient.addr_spec}],
            "subject": subject,
            "textContent": body,
        },
        timeout=8,
    )
    if response.status_code != 201:
        raise EmailDeliveryError("Email delivery unavailable")


def _send_smtp(sender: Address, recipient: Address, subject: str, body: str) -> None:
    password = settings.smtp_password.get_secret_value()
    if not settings.smtp_host or bool(settings.smtp_username) != bool(password):
        raise EmailDeliveryError("Email delivery unavailable")

    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    tls = ssl.create_default_context()
    if settings.smtp_security == "ssl":
        connection = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port or 465, timeout=8, context=tls)
    else:
        connection = smtplib.SMTP(settings.smtp_host, settings.smtp_port or 587, timeout=8)
    with connection as smtp:
        if settings.smtp_security == "starttls":
            smtp.starttls(context=tls)
        if settings.smtp_username:
            smtp.login(settings.smtp_username, password)
        if smtp.send_message(message, from_addr=sender.addr_spec, to_addrs=[recipient.addr_spec]):
            raise EmailDeliveryError("Email delivery unavailable")
