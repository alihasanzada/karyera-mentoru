from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, ApplicationRecord, PrivacyPreferences, User
from app.deps import current_user
from app.routers.cv import CV_CONSENT_VERSION
from app.services.mentor_conversations import empty_conversations
from app.services.privacy import delete_owned_history, lock_account, prune_account

router = APIRouter(prefix="/api/account/privacy", tags=["Privacy"])


class PrivacySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allow_cv_processing: StrictBool
    mask_contacts: StrictBool
    retention_days: Literal[7, 30, 90] | None


class DataSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[Literal["analyses", "mentor", "applications"]] = Field(min_length=1, max_length=3)
    confirmed: Literal[True]


def _data(row: PrivacyPreferences | None) -> dict:
    return {
        "allow_cv_processing": row.allow_cv_processing if row else True,
        "mask_contacts": row.mask_contacts if row else False,
        "retention_days": row.retention_days if row else None,
        "consent_version": CV_CONSENT_VERSION,
    }


def _locked_row(db: Session, user_id: int) -> PrivacyPreferences:
    lock_account(db, user_id)
    row = db.get(PrivacyPreferences, user_id)
    if row is None:
        row = PrivacyPreferences(user_id=user_id, allow_cv_processing=True, mask_contacts=False, revision=0)
        db.add(row)
    return row


@router.get("")
def get_privacy(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    return _data(db.get(PrivacyPreferences, user.id))


@router.put("")
def update_privacy(data: PrivacySettings, response: Response, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    row = _locked_row(db, user.id)
    changes = data.model_dump()
    if any(getattr(row, key) != value for key, value in changes.items()):
        for key, value in changes.items():
            setattr(row, key, value)
        row.revision += 1
    removed = prune_account(db, user.id, row.retention_days) if row.retention_days else 0
    result = {**_data(row), "removed_analyses": removed}
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


@router.post("/delete-data")
def delete_data(data: DataSelection, response: Response, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    if len(set(data.categories)) != len(data.categories):
        raise HTTPException(422, "Hər məlumat növünü yalnız bir dəfə seç.")
    user_id = user.id
    client_id = f"user-{user_id}"
    row = _locked_row(db, user_id)
    row.revision += 1
    removed = {}
    if "analyses" in data.categories:
        ids = list(db.scalars(select(AnalysisRecord.id).where(AnalysisRecord.client_id == client_id)))
        removed["analyses"] = delete_owned_history(db, client_id, ids)
    if "mentor" in data.categories:
        removed["mentor"] = empty_conversations(db, user_id)
    if "applications" in data.categories:
        removed["applications"] = db.execute(delete(ApplicationRecord).where(
            ApplicationRecord.client_id == client_id,
        )).rowcount
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return {"removed": removed}
