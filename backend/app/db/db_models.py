from datetime import date, datetime, timezone

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


def _utcnow() -> datetime:
    # These columns store UTC without a timezone on both databases.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AnalysisRecord(Base):
    __tablename__ = "analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    field_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    filename: Mapped[str] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    favorite: Mapped[bool | None] = mapped_column(nullable=True)
    score: Mapped[int | None] = mapped_column(nullable=True)
    cache_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ScoreShare(Base):
    __tablename__ = "score_shares"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    analysis_id: Mapped[int] = mapped_column(ForeignKey("analyses.id", ondelete="CASCADE"), index=True, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class RoadmapRecord(Base):
    __tablename__ = "roadmaps"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), index=True)
    evaluation_id: Mapped[int] = mapped_column(index=True)
    llm_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class RoadmapWorkspaceRecord(Base):
    __tablename__ = "roadmap_workspaces"
    roadmap_id: Mapped[int] = mapped_column(ForeignKey("roadmaps.id", ondelete="CASCADE"), primary_key=True)
    state_json: Mapped[str] = mapped_column(Text)


class EvaluationCache(Base):
    __tablename__ = "evaluation_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class AccountIdCursor(Base):
    __tablename__ = "account_id_cursor"
    singleton: Mapped[int] = mapped_column(primary_key=True)
    last_id: Mapped[int]


class AccountEmailChallenge(Base):
    __tablename__ = "account_email_challenges"
    purpose: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    code_mac: Mapped[str] = mapped_column(String(64))
    issued_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    attempts_left: Mapped[int]
    delivered: Mapped[bool]
    payload_json: Mapped[str] = mapped_column(Text)


class AccountAvatar(Base):
    __tablename__ = "account_avatars"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    image: Mapped[bytes] = mapped_column(LargeBinary)


class GoogleIdentity(Base):
    __tablename__ = "google_identities"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), unique=True)


class GoogleFlow(Base):
    __tablename__ = "google_flows"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64))
    verifier: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    login_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AuthenticatorFactor(Base):
    __tablename__ = "authenticator_factors"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    encrypted_seed: Mapped[bytes] = mapped_column(LargeBinary)
    enabled: Mapped[bool] = mapped_column(default=False)
    setup_expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_step: Mapped[int] = mapped_column(default=-1)


class BackupCode(Base):
    __tablename__ = "authenticator_backup_codes"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)


class AuthenticatorTicket(Base):
    __tablename__ = "authenticator_tickets"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    email_verified: Mapped[bool]
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    attempts_left: Mapped[int]


class PasskeyCredential(Base):
    __tablename__ = "passkey_credentials"
    credential_id: Mapped[str] = mapped_column(String(1500), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    rp_id: Mapped[str] = mapped_column(String(254))
    user_handle: Mapped[bytes] = mapped_column(LargeBinary)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)
    sign_count: Mapped[int]
    label: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class PasskeyFlow(Base):
    __tablename__ = "passkey_flows"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(12))
    challenge: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    login_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_handle: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    device_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)


class LoginActivity(Base):
    __tablename__ = "login_activity"
    __table_args__ = (Index("ix_login_activity_user_recent", "user_id", "started_at", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(DateTime)
    device_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)


class _EmailChallenge:
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    code_mac: Mapped[str] = mapped_column(String(64))
    issued_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    attempts_left: Mapped[int]
    delivered: Mapped[bool]


class LoginChallenge(_EmailChallenge, Base):
    __tablename__ = "login_challenges"


class ResetChallenge(_EmailChallenge, Base):
    __tablename__ = "password_reset_challenges"


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    profile_json: Mapped[str] = mapped_column(Text)


class MentorBlock(Base):
    # Legacy table kept intact for rollback; new moderation never reads or writes it.
    __tablename__ = "mentor_blocks"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    blocked_until: Mapped[datetime] = mapped_column(DateTime)


class MentorMessage(Base):
    __tablename__ = "mentor_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class MentorConversation(Base):
    __tablename__ = "mentor_conversations"
    __table_args__ = (UniqueConstraint("user_id", "is_default"), {"sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    is_default: Mapped[bool | None] = mapped_column(nullable=True)
    title: Mapped[str] = mapped_column(String(120))
    context_mode: Mapped[str] = mapped_column(String(12), default="auto")
    evaluation_id: Mapped[int | None] = mapped_column(nullable=True)
    context_after: Mapped[int] = mapped_column(default=0)
    revision: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class MentorMessageMeta(Base):
    __tablename__ = "mentor_message_meta"

    message_id: Mapped[int] = mapped_column(ForeignKey("mentor_messages.id", ondelete="CASCADE"), primary_key=True)
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("mentor_conversations.id"), index=True)
    rating: Mapped[int | None] = mapped_column(nullable=True)
    reported: Mapped[bool] = mapped_column(default=False)


class RoadmapCompletion(Base):
    __tablename__ = "roadmap_completions"

    roadmap_id: Mapped[int] = mapped_column(ForeignKey("roadmaps.id"), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(32), primary_key=True)


class ApplicationRecord(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), index=True)
    company: Mapped[str] = mapped_column(String(120))
    position: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="applied")
    applied_date: Mapped[date] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(Text, default="")
    next_step: Mapped[str] = mapped_column(String(255), default="")
    next_step_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    evaluation_id: Mapped[int | None] = mapped_column(nullable=True)
    interview_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class UserPreferences(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)


class SupportRequest(Base):
    __tablename__ = "support_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class AdminGrant(Base):
    __tablename__ = "admin_grants"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(40), primary_key=True)


class AdminSupportStatus(Base):
    __tablename__ = "admin_support_status"

    support_id: Mapped[int] = mapped_column(ForeignKey("support_requests.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))


class AdminAuditEvent(Base):
    __tablename__ = "admin_audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Keep the audit record when an operator account is erased.
    actor_id: Mapped[int]
    action: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[int | None]
    previous_status: Mapped[str | None] = mapped_column(String(16))
    new_status: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ProviderUsage(Base):
    __tablename__ = "provider_usage"

    scope: Mapped[int] = mapped_column(primary_key=True)
    period: Mapped[int] = mapped_column(primary_key=True)
    window_start: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    attempts: Mapped[int]


class PrivacyPreferences(Base):
    __tablename__ = "privacy_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    allow_cv_processing: Mapped[bool] = mapped_column(default=True)
    mask_contacts: Mapped[bool] = mapped_column(default=False)
    retention_days: Mapped[int | None] = mapped_column(nullable=True)
    revision: Mapped[int] = mapped_column(default=0)
