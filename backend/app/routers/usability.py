from datetime import timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from sqlalchemy.orm import Session

from app.db.database import get_db, upsert
from app.db.db_models import LoginSession, SupportRequest, User, UserPreferences
from app.deps import current_session, current_user
from app.routers.auth import EmailInput

router = APIRouter(prefix="/api", tags=["Usability"])


class PreferenceValues(BaseModel):
    theme: Literal["light", "dark", "system"] = "system"
    language: Literal["az", "en", "ru"] = "az"
    large_text: bool = False
    reduce_motion: bool = False
    onboarding_seen: bool = False


class FeedbackInput(BaseModel):
    kind: Literal["support", "bug", "feedback"]
    email: str | None = Field(default=None, max_length=254)
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2000)]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        return EmailInput(email=value).email if value else None

    @model_validator(mode="after")
    def require_support_contact(self):
        if self.kind == "support" and not self.email:
            raise ValueError("Dəstək üçün e-poçt ünvanını yaz.")
        return self


@router.get("/account/preferences")
def read_preferences(response: Response, login: LoginSession = Depends(current_session),
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "private, no-store"
    row = db.get(UserPreferences, user.id)
    return {"preferences": PreferenceValues.model_validate_json(row.value_json) if row else None,
            "expires_at": login.expires_at.replace(tzinfo=timezone.utc).isoformat()}


@router.put("/account/preferences")
def save_preferences(data: PreferenceValues, response: Response,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    statement = upsert(db.get_bind(), UserPreferences).values(user_id=user.id, value_json=data.model_dump_json())
    db.execute(statement.on_conflict_do_update(
        index_elements=[UserPreferences.user_id], set_={"value_json": statement.excluded.value_json},
    ))
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return data


@router.post("/support", status_code=201)
def submit_support(data: FeedbackInput, response: Response, db: Session = Depends(get_db)):
    db.add(SupportRequest(kind=data.kind, email=data.email, message=data.message))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}
