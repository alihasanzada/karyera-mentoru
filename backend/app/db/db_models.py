from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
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


class PrivacyPreferences(Base):
    __tablename__ = "privacy_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    allow_cv_processing: Mapped[bool] = mapped_column(default=True)
    mask_contacts: Mapped[bool] = mapped_column(default=False)
    retention_days: Mapped[int | None] = mapped_column(nullable=True)
    revision: Mapped[int] = mapped_column(default=0)
