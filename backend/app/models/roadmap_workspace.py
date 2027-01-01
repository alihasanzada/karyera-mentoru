from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints


Day = Annotated[int, Field(strict=True, ge=1, le=21)]
Minutes = Annotated[int, Field(strict=True, ge=5, le=480)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
TaskId = Annotated[str, StringConstraints(pattern=r"^(?:foundation-\d{1,3}|practice-\d{1,3}|interview-\d{1,3}|[a-f0-9]{32})$")]
ResourceId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{24}$")]


class TaskFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    details: Text = ""
    note: Text = ""
    day: Day
    minutes: Minutes = 30


class SavedTask(BaseModel):
    title: str
    details: str
    deliverable: str = ""
    note: str = ""
    day: Day
    minutes: Minutes = 30
    skipped: bool = False
    custom: bool = False


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date = Field(ge=date(2000, 1, 1), le=date(2099, 12, 31))
    daily_minutes: Minutes
    auto_redistribute: StrictBool = False


class WorkspaceState(BaseModel):
    revision: int = 0
    paused: bool = False
    schedule: Schedule | None = None
    edits: dict[str, SavedTask] = Field(default_factory=dict)
    bookmarks: set[str] = Field(default_factory=set)
    reported: set[str] = Field(default_factory=set)


class WorkspaceTask(SavedTask):
    id: str
    completed: bool


class WorkspaceResource(BaseModel):
    id: str
    title: str
    provider: str
    query: str
    bookmarked: bool
    reported: bool


class WorkspaceView(BaseModel):
    revision: int
    paused: bool
    schedule: Schedule | None
    tasks: list[WorkspaceTask]
    resources: list[WorkspaceResource]


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Annotated[int, Field(strict=True, ge=0)]


class EditTask(Action):
    kind: Literal["edit"]
    id: TaskId
    task: TaskFields


class AddTask(Action):
    kind: Literal["add"]
    task: TaskFields


class SkipTask(Action):
    kind: Literal["skip"]
    id: TaskId
    skipped: StrictBool


class PausePlan(Action):
    kind: Literal["pause"]
    paused: StrictBool


class UpdateSchedule(Action):
    kind: Literal["schedule"]
    schedule: Schedule


class Reschedule(Action):
    kind: Literal["redistribute"]
    from_day: Day


class BookmarkResource(Action):
    kind: Literal["bookmark"]
    id: ResourceId
    bookmarked: StrictBool


class ReportResource(Action):
    kind: Literal["report"]
    id: ResourceId
    reason: Literal["broken", "outdated"]


WorkspaceAction = Annotated[
    EditTask | AddTask | SkipTask | PausePlan | UpdateSchedule | Reschedule | BookmarkResource | ReportResource,
    Field(discriminator="kind"),
]
