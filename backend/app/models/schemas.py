from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from app.models.roadmap_workspace import WorkspaceView


class UploadResponse(BaseModel):
    filename: str
    pages: int
    characters: int
    text: str


class Recommendation(BaseModel):
    title: str = Field(description="Short recommendation title")
    details: str = Field(description="What to do, 1-3 sentences with concrete steps")
    priority: Literal["high", "medium", "low"]


class CVAnalysis(BaseModel):
    summary: str = Field(description="Overall assessment of the CV in 2-3 sentences")
    cv_score: int = Field(description="CV quality score as an integer from 0 to 100")
    detected_skills: list[str] = Field(description="Skills found in the CV")
    strengths: list[str]
    weaknesses: list[str]
    missing_skills: list[str] = Field(description="Skills missing for the candidate's profile")
    recommendations: list[Recommendation]


class AnalyzeResponse(BaseModel):
    filename: str
    pages: int
    analysis: CVAnalysis


class SkillCheck(BaseModel):
    skill: str = Field(description="Skill name exactly as written in the role file")
    status: Literal["has", "partial", "missing"]
    evidence: str = Field(description="Verbatim CV excerpt supporting the status, empty if missing")


class ActionStep(BaseModel):
    title: str
    details: str = Field(description="Concrete actions, 1-3 sentences")
    timeframe: str = Field(description="Approximate duration, for example 2 weeks")


class MatchLLMOutput(BaseModel):
    required: list[SkillCheck]
    preferred: list[SkillCheck]
    summary: str = Field(description="2-3 sentences on the candidate's readiness for this field")
    action_plan: list[ActionStep]


class FieldInfo(BaseModel):
    id: str
    name: str
    group: str
    role: str
    level: str
    description: str


class MatchResponse(BaseModel):
    filename: str
    pages: int
    field_id: str
    field_name: str
    match_score: int
    readiness: Literal["ready", "almost_ready", "needs_work"]
    required_skills: list[SkillCheck]
    preferred_skills: list[SkillCheck]
    summary: str
    action_plan: list[ActionStep]


class PlanProgress(BaseModel):
    days: int
    total: int
    done: int
    percent: int


class HistoryItem(BaseModel):
    id: int
    kind: Literal["match", "cv", "evaluation"]
    field_id: str | None = None
    filename: str
    title: str | None = None
    favorite: bool = False
    score: int | None = None
    created_at: str
    plan_progress: PlanProgress | None = None


class HistoryDetail(HistoryItem):
    result: dict


class HistoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    favorite: StrictBool = False


class ScoreCategory(BaseModel):
    score: int = Field(description="Integer from 0 to 100")
    reasoning: str
    positives: list[str]
    issues: list[str]
    fixes: list[str]


class CriterionResult(BaseModel):
    id: str = ""
    label: str
    status: Literal["has", "partial", "missing"]
    weight: int = 0
    evidence: str = ""


class CategoryResult(ScoreCategory):
    key: Literal["structure", "ats", "impact", "field_fit"]
    label: str
    criteria: list[CriterionResult] = []


class CriterionVerdict(BaseModel):
    id: str = Field(description="Criterion id copied exactly from the input")
    status: Literal["yes", "partial", "no"]
    quote: str = Field(description="Verbatim CV excerpt of at most 12 words, empty when status is no")


class EvaluationLLMOutput(BaseModel):
    summary: str
    detected_skills: list[str]
    verdicts: list[CriterionVerdict]


class EvaluationResponse(BaseModel):
    evaluation_id: int | None = None
    filename: str
    pages: int
    field_id: str
    field_name: str
    overall_score: int
    readiness: Literal["ready", "almost_ready", "needs_work"]
    summary: str
    categories: list[CategoryResult]
    detected_skills: list[str]
    strengths: list[str]
    weaknesses: list[str]
    recommendations: list[Recommendation]
    match: MatchResponse


class ResourceItem(BaseModel):
    title: str = Field(description="Resource name, for example a playlist, documentation or certification name")
    kind: Literal["video", "docs", "course", "certification", "practice"]
    provider: str = Field(description="Platform or publisher, for example YouTube or Cisco Networking Academy")
    cost: Literal["free", "freemium", "paid"]
    search_query: str = Field(description="Short English query that finds this resource on a search engine")


class GapInsight(BaseModel):
    skill: str = Field(description="Skill name copied exactly from the input")
    why_it_matters: str
    resources: list[ResourceItem]


class DailyTask(BaseModel):
    day: int = Field(description="Day number inside the phase range, for example 3")
    title: str
    details: str
    deliverable: str = Field(description="Measurable output of the task")


class LegacyWeeklyTask(BaseModel):
    week: int
    title: str
    details: str
    deliverable: str


class PhasePlan(BaseModel):
    goal: str
    milestone: str
    tasks: list[DailyTask]


class RoadmapLLMOutput(BaseModel):
    summary: str
    gaps: list[GapInsight]
    foundation: PhasePlan
    practice: PhasePlan
    interview: PhasePlan


class LegacyPhasePlan(BaseModel):
    goal: str
    milestone: str
    tasks: list[LegacyWeeklyTask]


class LegacyRoadmapOutput(BaseModel):
    summary: str
    gaps: list[GapInsight]
    foundation: LegacyPhasePlan
    practice: LegacyPhasePlan
    interview: LegacyPhasePlan


class GapSkill(BaseModel):
    skill: str
    tier: Literal["required", "preferred"]
    status: Literal["has", "partial", "missing"]
    evidence: str
    priority: Literal["critical", "important", "nice_to_have"] | None = None
    why_it_matters: str = ""
    resources: list[ResourceItem] = []


class CareerGap(BaseModel):
    required_coverage: int
    preferred_coverage: int
    skills: list[GapSkill]


class RoadmapPhaseResult(BaseModel):
    key: Literal["foundation", "practice", "interview"]
    label: str
    days: str
    goal: str
    milestone: str
    tasks: list[DailyTask | LegacyWeeklyTask]


class RoadmapResponse(BaseModel):
    evaluation_id: int
    field_id: str
    field_name: str
    generated: bool
    summary: str
    career_gap: CareerGap
    roadmap: list[RoadmapPhaseResult]
    format: Literal["daily", "legacy_weekly"] = "daily"
    completed_task_ids: list[str] = Field(default_factory=list)
    workspace: WorkspaceView | None = None


class CompletionUpdate(BaseModel):
    completed: bool


ProfileName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
SkillName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class ProfileInput(BaseModel):
    name: ProfileName = ""
    surname: ProfileName = ""
    field_id: str = Field(default="", max_length=64)
    education: str = Field(default="", max_length=240)
    interests: str = Field(default="", max_length=240)
    skills: list[SkillName] = Field(default_factory=list, max_length=24)


MentorQuestion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class MentorTurn(BaseModel):
    question: MentorQuestion
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class MentorRequest(BaseModel):
    question: MentorQuestion
    evaluation_id: int | None = Field(default=None, gt=0)
    # Older clients may send history. The mentor uses the account's saved turns.
    history: list[MentorTurn] = Field(default_factory=list, max_length=3)


class MentorReply(BaseModel):
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


# --- Applications tracker ---

ApplicationStatus = Literal["applied", "interview", "offer", "rejected"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]

# Only next_step_date may be set back to null on update.
_NOT_NULLABLE = ("company", "position", "status", "applied_date", "notes", "next_step", "interview_feedback")
ApplicationEvaluationId = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class ApplicationCreate(BaseModel):
    company: ShortText
    position: ShortText
    status: ApplicationStatus = "applied"
    applied_date: date | None = Field(default=None, description="Defaults to today (UTC)")
    notes: str = Field(default="", max_length=2000)
    next_step: str = Field(default="", max_length=255)
    next_step_date: date | None = None
    evaluation_id: ApplicationEvaluationId | None = None
    interview_feedback: str = Field(default="", max_length=2000)


class ApplicationUpdate(BaseModel):
    """PATCH body: only the fields that are sent are changed."""

    company: ShortText | None = None
    position: ShortText | None = None
    status: ApplicationStatus | None = None
    applied_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    next_step: str | None = Field(default=None, max_length=255)
    next_step_date: date | None = None
    archived: StrictBool = False
    evaluation_id: ApplicationEvaluationId | None = None
    interview_feedback: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _reject_null_for_required(self):
        for name in _NOT_NULLABLE:
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class ApplicationOut(BaseModel):
    id: int
    company: str
    position: str
    status: ApplicationStatus
    applied_date: date
    notes: str
    next_step: str
    next_step_date: date | None = None
    archived: bool = False
    evaluation_id: int | None = None
    interview_feedback: str = ""
    created_at: str
    updated_at: str


# --- AI Mentor çatı ---

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: MentorQuestion


class ChatRequest(BaseModel):
    # Son mesajlar; sonuncu istifadəçinin sualı olmalıdır
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _last_is_user(self):
        if self.messages[-1].role != "user":
            raise ValueError("the last message must come from the user")
        return self


class ChatResponse(BaseModel):
    reply: str
