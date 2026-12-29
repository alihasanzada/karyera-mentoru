from collections import defaultdict
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.db_models import RoadmapWorkspaceRecord, SupportRequest
from app.models.roadmap_workspace import (
    AddTask, BookmarkResource, EditTask, PausePlan, ReportResource, Reschedule, SavedTask, SkipTask,
    UpdateSchedule, WorkspaceAction, WorkspaceResource, WorkspaceState, WorkspaceTask, WorkspaceView,
)
from app.models.schemas import DailyTask, RoadmapResponse


def workspace_state(db: Session, roadmap_id: int) -> WorkspaceState:
    row = db.get(RoadmapWorkspaceRecord, roadmap_id)
    return WorkspaceState.model_validate_json(row.state_json) if row else WorkspaceState()


def save_workspace(db: Session, roadmap_id: int, state: WorkspaceState) -> None:
    row = db.get(RoadmapWorkspaceRecord, roadmap_id)
    if row is None:
        row = RoadmapWorkspaceRecord(roadmap_id=roadmap_id)
        db.add(row)
    row.state_json = state.model_dump_json()


def plan_tasks(response: RoadmapResponse, state: WorkspaceState) -> dict[str, SavedTask]:
    tasks = {}
    for phase in response.roadmap:
        for index, task in enumerate(phase.tasks):
            if not isinstance(task, DailyTask):
                continue
            key = f"{phase.key}-{index}"
            tasks[key] = state.edits.get(key) or SavedTask(
                title=task.title, details=task.details, deliverable=task.deliverable, day=task.day,
            )
    tasks.update({key: task for key, task in state.edits.items() if task.custom})
    return tasks


def _resources(response: RoadmapResponse, state: WorkspaceState) -> dict[str, WorkspaceResource]:
    resources = {}
    for skill in response.career_gap.skills:
        for item in skill.resources:
            key = sha256(f"{item.provider}\0{item.search_query}\0{item.title}".encode()).hexdigest()[:24]
            resources[key] = WorkspaceResource(id=key, title=item.title, provider=item.provider,
                                               query=item.search_query, bookmarked=key in state.bookmarks,
                                               reported=key in state.reported)
    return resources


def attach_workspace(response: RoadmapResponse, state: WorkspaceState) -> RoadmapResponse:
    if not response.generated or response.format != "daily":
        return response
    completed = set(response.completed_task_ids)
    response.workspace = WorkspaceView(
        revision=state.revision, paused=state.paused, schedule=state.schedule,
        tasks=[WorkspaceTask(id=key, completed=key in completed, **task.model_dump())
               for key, task in sorted(plan_tasks(response, state).items(), key=lambda item: item[1].day)],
        resources=list(_resources(response, state).values()),
    )
    return response


def _redistribute(state: WorkspaceState, tasks: dict[str, SavedTask], completed: set[str], from_day: int) -> None:
    if not state.schedule or state.paused:
        raise HTTPException(409, "Aktiv plan və gündəlik vaxt ayarı tələb olunur.")
    occupied: dict[int, int] = defaultdict(int)
    overdue = []
    for key, task in sorted(tasks.items(), key=lambda item: item[1].day):
        if task.skipped or key in completed:
            continue
        if task.day < from_day:
            overdue.append((key, task))
        else:
            occupied[task.day] += task.minutes
    placements = {}
    for key, task in overdue:
        for day in range(from_day, 22):
            if occupied[day] + task.minutes <= state.schedule.daily_minutes:
                placements[key] = task.model_copy(update={"day": day})
                occupied[day] += task.minutes
                break
        else:
            raise HTTPException(409, "Qalan günlərdə kifayət qədər vaxt yoxdur.")
    state.edits.update(placements)


def apply_action(db: Session, response: RoadmapResponse, state: WorkspaceState, action: WorkspaceAction) -> None:
    if action.revision != state.revision:
        raise HTTPException(409, "Plan dəyişib. Son vəziyyəti yoxla və yenidən cəhd et.")
    tasks = plan_tasks(response, state)
    completed = set(response.completed_task_ids)
    if isinstance(action, (EditTask, SkipTask)):
        task = tasks.get(action.id)
        if task is None:
            raise HTTPException(404, "Tapşırıq tapılmadı.")
        if isinstance(action, SkipTask):
            if action.skipped and action.id in completed:
                raise HTTPException(409, "Əvvəlcə tamamlanma işarəsini sil.")
            changes = {"skipped": action.skipped}
        else:
            changes = action.task.model_dump()
        state.edits[action.id] = task.model_copy(update=changes)
    elif isinstance(action, AddTask):
        if sum(task.custom for task in tasks.values()) >= 30:
            raise HTTPException(422, "Ən çox 30 şəxsi tapşırıq əlavə etmək olar.")
        state.edits[uuid4().hex] = SavedTask(**action.task.model_dump(), custom=True)
    elif isinstance(action, PausePlan):
        state.paused = action.paused
    elif isinstance(action, UpdateSchedule):
        state.schedule = action.schedule
    elif isinstance(action, Reschedule):
        _redistribute(state, tasks, completed, action.from_day)
    elif isinstance(action, (BookmarkResource, ReportResource)):
        resource = _resources(response, state).get(action.id)
        if resource is None:
            raise HTTPException(404, "Resurs tapılmadı.")
        if isinstance(action, BookmarkResource):
            if action.bookmarked:
                state.bookmarks.add(resource.id)
            else:
                state.bookmarks.discard(resource.id)
        elif resource.id not in state.reported:
            db.add(SupportRequest(kind="bug", email=None, message=(
                f"Roadmap resource ({action.reason}): {resource.title[:200]} — {resource.provider[:120]}"
            )))
            state.reported.add(resource.id)
    state.revision += 1
