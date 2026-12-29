from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ConversationTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title


class ConversationContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "none", "saved"]
    evaluation_id: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)] | None = None

    @model_validator(mode="after")
    def require_selected_analysis(self):
        if (self.mode == "saved") != (self.evaluation_id is not None):
            raise ValueError("CV konteksti düzgün seçilməyib.")
        return self


class MentorRating(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: Literal["up", "down", "clear"]


class MentorReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500)]
