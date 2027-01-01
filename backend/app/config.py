from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repository root (karyera-mentoru/)
BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    # Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-lite-latest"
    gemini_models: str = ""  # comma-separated fallback chain

    gemini_account_attempts_per_minute: int = Field(default=8, ge=1)
    gemini_account_attempts_per_day: int = Field(default=40, ge=1)
    gemini_global_attempts_per_day: int = Field(default=300, ge=1)

    auth_mode: Literal["password", "email-otp"] = "password"
    verify_signup_email: bool = False
    admin_audit_retention_days: int = Field(default=90, ge=1, le=3650)
    security_alert_webhook_url: SecretStr = SecretStr("")
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = ""
    authenticator_key: SecretStr = SecretStr("")
    passkey_origin: str = ""
    otp_secret: SecretStr = SecretStr("")
    smtp_host: str = ""
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl"] = "starttls"
    smtp_from: str = ""
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    email_provider: Literal["smtp", "brevo"] = "smtp"
    brevo_api_key: SecretStr = SecretStr("")
    brevo_from_email: str = ""

    # Application
    app_name: str = "Karyera Mentoru"
    max_upload_mb: int = 5
    cv_ocr_command: str = ""
    cv_ocr_languages: str = "aze+eng"
    database_path: Path = BASE_DIR / "karyera.db"
    database_url: SecretStr = SecretStr("")
    render: bool = False  # Set automatically by Render.

    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    def check_render_config(self) -> None:
        if not self.render:
            return
        if not self.database_url.get_secret_value():
            raise RuntimeError("DATABASE_URL is required on Render.")
        if self.auth_mode != "email-otp" or self.email_provider != "brevo":
            raise RuntimeError("Set AUTH_MODE=email-otp and EMAIL_PROVIDER=brevo on Render.")
        if not self.brevo_from_email or not self.brevo_api_key.get_secret_value():
            raise RuntimeError("BREVO_FROM_EMAIL and BREVO_API_KEY are required on Render.")
        if len(self.otp_secret.get_secret_value().encode("utf-8")) < 32:
            raise RuntimeError("Set a fresh OTP_SECRET of at least 32 bytes on Render.")

    @property
    def signup_needs_verification(self) -> bool:
        return self.render or self.verify_signup_email

    @property
    def model_chain(self) -> list[str]:
        names = [m.strip() for m in self.gemini_models.split(",") if m.strip()]
        return names or [self.gemini_model]


settings = Settings()
