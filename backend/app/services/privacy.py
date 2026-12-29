import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.db.database import SessionLocal
from app.db.db_models import AnalysisRecord, PrivacyPreferences, User, UserProfile
from app.models.schemas import ProfileInput
from app.services.history import delete_analysis_cache, delete_roadmaps, unlink_deleted_evaluations


@dataclass(frozen=True)
class CVPolicy:
    revision: int
    allowed: bool
    mask: bool


def policy_for(db: Session, user_id: int) -> CVPolicy:
    row = db.get(PrivacyPreferences, user_id, populate_existing=True)
    return CVPolicy(row.revision, row.allow_cv_processing, row.mask_contacts) if row else CVPolicy(0, True, False)


def lock_account(db: Session, user_id: int) -> None:
    if db.get_bind().dialect.name == "sqlite":
        exists = db.execute(update(User).where(User.id == user_id).values(id=User.id)).rowcount
    else:
        exists = db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    if not exists:
        raise HTTPException(401, "Hesab tapılmadı.")


def start_cv(db: Session, user_id: int) -> CVPolicy:
    policy = policy_for(db, user_id)
    if not policy.allowed:
        raise HTTPException(403, "CV məlumatlarının emalı məxfilik ayarlarında dayandırılıb.")
    return policy


def ensure_current_policy(db: Session, user_id: int, policy: CVPolicy, *, writing: bool) -> None:
    if writing:
        lock_account(db, user_id)
    if policy_for(db, user_id) != policy:
        raise HTTPException(409, "Məxfilik ayarları dəyişib. Sorğunu yenidən başlat.")


def mask_contacts(db: Session, user_id: int, text: str) -> str:
    profile = db.get(UserProfile, user_id)
    if profile:
        data = ProfileInput.model_validate_json(profile.profile_json)
        if data.name and data.surname:
            for parts in ((data.name, data.surname), (data.surname, data.name)):
                name = r"\s+".join(re.escape(part) for part in parts)
                text = re.sub(rf"(?<!\w){name}(?!\w)", "[name hidden]", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![\w@])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w@])", "[email hidden]", text)
    return re.sub(
        r"(?<!\d)(?:\+?994[ .()-]*)?(?:\(?0?(?:10|40|50|51|55|60|70|77|99|12)\)?[ .()-]*)"
        r"\d{3}[ .-]*\d{2}[ .-]*\d{2}(?!\d)",
        "[phone hidden]", text,
    )


def delete_owned_history(db: Session, client_id: str, ids: list[int]) -> int:
    if not ids:
        return 0
    delete_roadmaps(db, client_id, ids)
    delete_analysis_cache(db, client_id, ids)
    unlink_deleted_evaluations(db, client_id, ids)
    result = db.execute(delete(AnalysisRecord).where(
        AnalysisRecord.client_id == client_id, AnalysisRecord.id.in_(ids),
    ))
    return result.rowcount


def prune_account(db: Session, user_id: int, days: int) -> int:
    client_id = f"user-{user_id}"
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)
    ids = list(db.scalars(select(AnalysisRecord.id).where(
        AnalysisRecord.client_id == client_id, AnalysisRecord.created_at < cutoff,
    )))
    return delete_owned_history(db, client_id, ids)


def purge_expired_history() -> None:
    with SessionLocal() as db:
        user_ids = list(db.scalars(select(PrivacyPreferences.user_id).where(
            PrivacyPreferences.retention_days.is_not(None),
        )))
    for user_id in user_ids:
        with SessionLocal.begin() as db:
            lock_account(db, user_id)
            row = db.get(PrivacyPreferences, user_id)
            if row and row.retention_days:
                prune_account(db, user_id, row.retention_days)
