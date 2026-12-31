from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db.database import get_db, upsert
from app.db.db_models import AnalysisRecord, RoadmapCompletion, RoadmapRecord, RoadmapWorkspaceRecord, User
from app.deps import current_user, get_client_id
from app.models.schemas import (
    CompletionUpdate, EvaluationResponse, LegacyRoadmapOutput, RoadmapLLMOutput, RoadmapResponse,
)
from app.models.roadmap_workspace import WorkspaceAction, WorkspaceState
from app.services.roadmap import build_response, generate_roadmap_plan, read_plan
from app.services.privacy import ensure_current_policy, start_cv
from app.services.roadmap_workspace import apply_action, attach_workspace, plan_tasks, save_workspace, workspace_state

from app.services.provider_budget import provider_budget_scope

router = APIRouter(prefix="/api/roadmap", tags=["Roadmap"])
EVALUATION_NOT_FOUND = "Qiymətləndirmə tapılmadı."
ROADMAP_NOT_FOUND = "Saxlanmış plan tapılmadı."


def load_evaluation(db: Session, client_id: str, evaluation_id: int) -> EvaluationResponse:
    raw = db.scalar(select(AnalysisRecord.result_json).where(
        AnalysisRecord.id == evaluation_id,
        AnalysisRecord.client_id == client_id,
        AnalysisRecord.kind == "evaluation",
    ))
    if raw is None:
        raise HTTPException(404, EVALUATION_NOT_FOUND)
    try:
        return EvaluationResponse.model_validate_json(raw)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Bu qiymətləndirmənin formatı köhnədir. CV-ni yenidən analiz et.",
        )


def _find_record(db: Session, client_id: str, evaluation_id: int) -> RoadmapRecord | None:
    return db.scalar(
        select(RoadmapRecord).where(
            RoadmapRecord.client_id == client_id,
            RoadmapRecord.evaluation_id == evaluation_id,
        ).order_by(RoadmapRecord.id.desc()).limit(1)
    )


def _completed_ids(db: Session, roadmap_id: int) -> list[str]:
    return list(db.scalars(select(RoadmapCompletion.task_id).where(
        RoadmapCompletion.roadmap_id == roadmap_id,
    ).order_by(RoadmapCompletion.task_id)))


def _saved_response(db: Session, evaluation: EvaluationResponse, record: RoadmapRecord,
                    plan: RoadmapLLMOutput | LegacyRoadmapOutput | None = None) -> RoadmapResponse:
    if plan is None:
        plan = read_plan(record.llm_json)
    response = build_response(record.evaluation_id, evaluation, plan, _completed_ids(db, record.id))
    return attach_workspace(response, workspace_state(db, record.id))


def load_saved_roadmap(db: Session, client_id: str, evaluation_id: int,
                       evaluation: EvaluationResponse) -> RoadmapResponse:
    record = _find_record(db, client_id, evaluation_id)
    if record is None:
        return build_response(evaluation_id, evaluation, None)
    return _saved_response(db, evaluation, record)


@router.get("/catalog")
def roadmap_catalog(client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    latest = select(func.max(RoadmapRecord.id)).where(RoadmapRecord.client_id == client_id).group_by(
        RoadmapRecord.evaluation_id,
    )
    plans = db.execute(select(
        RoadmapRecord, RoadmapWorkspaceRecord.state_json, AnalysisRecord.filename, AnalysisRecord.title,
    ).join(AnalysisRecord, AnalysisRecord.id == RoadmapRecord.evaluation_id)
        .outerjoin(RoadmapWorkspaceRecord, RoadmapWorkspaceRecord.roadmap_id == RoadmapRecord.id)
        .where(RoadmapRecord.id.in_(latest), AnalysisRecord.client_id == client_id, AnalysisRecord.kind == "evaluation")
        .order_by(RoadmapRecord.id.desc()).limit(50)).all()
    done = {}
    if plans:
        for plan_id, task_id in db.execute(select(RoadmapCompletion.roadmap_id, RoadmapCompletion.task_id).where(
            RoadmapCompletion.roadmap_id.in_([record.id for record, *_ in plans]),
        )):
            done.setdefault(plan_id, set()).add(task_id)
    result = []
    for record, raw_state, filename, title in plans:
        plan = read_plan(record.llm_json)
        if plan is None:
            continue
        state = WorkspaceState.model_validate_json(raw_state) if raw_state else WorkspaceState()
        active_ids = {f"{phase}-{index}" for phase in ("foundation", "practice", "interview")
                      for index, _ in enumerate(getattr(plan, phase).tasks)}
        active_ids.update(key for key, task in state.edits.items() if task.custom)
        active_ids.difference_update(key for key, task in state.edits.items() if task.skipped)
        result.append({
            "evaluation_id": record.evaluation_id, "title": title or filename, "paused": state.paused,
            "completed": bool(active_ids) and active_ids <= done.get(record.id, set()),
        })
    return result


@router.get("/{evaluation_id}", response_model=RoadmapResponse)
def get_roadmap(
    evaluation_id: int,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    evaluation = load_evaluation(db, client_id, evaluation_id)
    return load_saved_roadmap(db, client_id, evaluation_id, evaluation)


@router.post("/{evaluation_id}", response_model=RoadmapResponse, dependencies=[Depends(provider_budget_scope)])
async def create_roadmap(
    evaluation_id: int,
    request: Request,
    client_id: str = Depends(get_client_id),
    db: Session = Depends(get_db),
):
    bind = db.get_bind()
    db.rollback()

    async def generate() -> RoadmapResponse:
        with Session(bind=bind) as writer:
            return await _generate_roadmap(writer, client_id, evaluation_id)

    return await request.app.state.roadmaps.run((bind, client_id, evaluation_id), generate)


async def _generate_roadmap(db: Session, client_id: str, evaluation_id: int) -> RoadmapResponse:
    evaluation = load_evaluation(db, client_id, evaluation_id)
    record = _find_record(db, client_id, evaluation_id)
    if record is not None and (plan := read_plan(record.llm_json)) is not None:
        return _saved_response(db, evaluation, record, plan)
    db.rollback()
    llm = await generate_roadmap_plan(evaluation)

    # Lock the evaluation before checking for a plan made by a concurrent request.
    _lock_evaluation(db, client_id, evaluation_id)
    record = _find_record(db, client_id, evaluation_id)
    if record is not None and (plan := read_plan(record.llm_json)) is not None:
        return _saved_response(db, evaluation, record, plan)
    if record is None:
        record = RoadmapRecord(client_id=client_id, evaluation_id=evaluation_id)
        db.add(record)
    record.llm_json = llm.model_dump_json()
    db.commit()
    return attach_workspace(build_response(evaluation_id, evaluation, llm), WorkspaceState())


def _lock_evaluation(db: Session, client_id: str, evaluation_id: int) -> None:
    cursor = db.execute(update(AnalysisRecord).where(
        AnalysisRecord.id == evaluation_id,
        AnalysisRecord.client_id == client_id,
        AnalysisRecord.kind == "evaluation",
    ).values(id=AnalysisRecord.id))
    if not cursor.rowcount:
        raise HTTPException(404, EVALUATION_NOT_FOUND)


def _saved_plan(db: Session, client_id: str, evaluation_id: int):
    record = _find_record(db, client_id, evaluation_id)
    if record is None or (plan := read_plan(record.llm_json)) is None:
        raise HTTPException(404, ROADMAP_NOT_FOUND)
    return record, plan


def _clear_completions(db: Session, roadmap_id: int) -> None:
    db.execute(delete(RoadmapCompletion).where(RoadmapCompletion.roadmap_id == roadmap_id))


@router.delete("/{evaluation_id}/progress", response_model=RoadmapResponse)
def reset_progress(evaluation_id: int, client_id: str = Depends(get_client_id),
                   db: Session = Depends(get_db)):
    _lock_evaluation(db, client_id, evaluation_id)
    evaluation = load_evaluation(db, client_id, evaluation_id)
    record, plan = _saved_plan(db, client_id, evaluation_id)
    response = build_response(evaluation_id, evaluation, plan)
    attach_workspace(response, workspace_state(db, record.id))
    _clear_completions(db, record.id)
    db.commit()
    return response


@router.post("/{evaluation_id}/regenerate", response_model=RoadmapResponse, dependencies=[Depends(provider_budget_scope)])
async def regenerate_roadmap(evaluation_id: int, request: Request, user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    user_id = user.id
    client_id = f"user-{user_id}"
    bind = db.get_bind()
    db.rollback()

    async def generate() -> RoadmapResponse:
        with Session(bind=bind) as writer:
            return await _replace_plan(writer, user_id, client_id, evaluation_id)

    return await request.app.state.roadmaps.run((bind, client_id, evaluation_id, "regenerate"), generate)


async def _replace_plan(db: Session, user_id: int, client_id: str, evaluation_id: int) -> RoadmapResponse:
    evaluation = load_evaluation(db, client_id, evaluation_id)
    record, plan = _saved_plan(db, client_id, evaluation_id)
    if isinstance(plan, LegacyRoadmapOutput):
        raise HTTPException(409, "Əvvəlki 30/60/90 günlük plan saxlanılır və yenidən yaradılmır.")
    policy = start_cv(db, user_id)
    state = workspace_state(db, record.id)
    previous = (record.id, record.llm_json, _completed_ids(db, record.id), state.revision)
    db.rollback()

    replacement = await generate_roadmap_plan(evaluation)
    response = build_response(evaluation_id, evaluation, replacement)
    ensure_current_policy(db, user_id, policy, writing=True)
    _lock_evaluation(db, client_id, evaluation_id)
    record, _ = _saved_plan(db, client_id, evaluation_id)
    state = workspace_state(db, record.id)
    if previous != (record.id, record.llm_json, _completed_ids(db, record.id), state.revision):
        raise HTTPException(409, "Plan dəyişib. Son vəziyyəti yoxla və yenidən cəhd et.")
    _clear_completions(db, record.id)
    record.llm_json = replacement.model_dump_json()
    state = WorkspaceState(revision=state.revision + 1, schedule=state.schedule, paused=state.paused)
    save_workspace(db, record.id, state)
    db.commit()
    return attach_workspace(response, state)


@router.put("/{evaluation_id}/workspace", response_model=RoadmapResponse)
def update_workspace(evaluation_id: int, action: WorkspaceAction,
                     client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    _lock_evaluation(db, client_id, evaluation_id)
    evaluation = load_evaluation(db, client_id, evaluation_id)
    record, plan = _saved_plan(db, client_id, evaluation_id)
    if isinstance(plan, LegacyRoadmapOutput):
        raise HTTPException(409, "Bu saxlanmış plan redaktə edilə bilmir.")
    response = build_response(evaluation_id, evaluation, plan, _completed_ids(db, record.id))
    state = workspace_state(db, record.id)
    apply_action(db, response, state, action)
    save_workspace(db, record.id, state)
    db.commit()
    return attach_workspace(response, state)


@router.put("/{evaluation_id}/tasks/{task_id}", response_model=RoadmapResponse)
def set_completion(evaluation_id: int, task_id: str, payload: CompletionUpdate,
                   client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    # Serialize progress updates with history deletion before resolving ownership and task IDs.
    _lock_evaluation(db, client_id, evaluation_id)
    evaluation = load_evaluation(db, client_id, evaluation_id)
    record = _find_record(db, client_id, evaluation_id)
    if record is None:
        raise HTTPException(404, "Tapşırıq tapılmadı.")
    response = build_response(evaluation_id, evaluation, read_plan(record.llm_json))
    state = workspace_state(db, record.id)
    if response.format == "daily":
        task_ids = {key for key, task in plan_tasks(response, state).items() if not task.skipped}
        if state.paused:
            raise HTTPException(409, "Plan dayandırılıb. Davam etmək üçün planı yenidən aktiv et.")
    else:
        task_ids = {f"{phase.key}-{i}" for phase in response.roadmap for i in range(len(phase.tasks))}
    if task_id not in task_ids:
        raise HTTPException(404, "Tapşırıq tapılmadı.")
    if payload.completed:
        db.execute(upsert(db.get_bind(), RoadmapCompletion)
                   .values(roadmap_id=record.id, task_id=task_id)
                   .on_conflict_do_nothing())
    else:
        db.execute(delete(RoadmapCompletion).where(
            RoadmapCompletion.roadmap_id == record.id, RoadmapCompletion.task_id == task_id,
        ))
    response.completed_task_ids = _completed_ids(db, record.id)
    db.commit()
    return attach_workspace(response, state)
