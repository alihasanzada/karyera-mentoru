import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, MentorConversation, MentorMessage, MentorMessageMeta, SupportRequest, User
from app.deps import current_user
from app.models.mentor_conversations import ConversationContext, ConversationTitle, MentorRating, MentorReport
from app.models.schemas import MentorReply, MentorRequest, MentorTurn
from app.routers.profile import load_profile
from app.routers.roadmap import load_evaluation, load_saved_roadmap
from app.services.ai_analyzer import define_task, encode_context, generate_structured
from app.services.matcher import ROLES
from app.services.roadmap import PHASES
from app.services.mentor_conversations import (
    DEFAULT_TITLE, MAX_CONVERSATIONS, conversation, empty_conversations, message_in,
    serialize_conversation, serialize_turn, serialize_turns, turns,
)
from app.services.privacy import ensure_current_policy, lock_account, policy_for

from app.services.provider_budget import provider_budget_scope
from app.services.mentor_moderation import moderate
from urllib.parse import urlencode
import re

router = APIRouter(prefix="/api/mentor", tags=["Mentor"])
MENTOR = define_task("mentor", "mentor.txt", MentorReply)


def _history(db: Session, user_id: int, limit: int, identifier: int = 0,
             after: int = 0, before: int | None = None) -> list[MentorTurn]:
    query = turns(user_id, identifier).where(MentorMessage.id > after)
    if before is not None:
        query = query.where(MentorMessage.id < before)
    recent = db.execute(query.order_by(MentorMessage.id.desc()).limit(limit)).all()
    return [MentorTurn(question=row.question, answer=row.answer) for row, _ in reversed(recent)]


@router.get("/history", response_model=list[MentorTurn])
def mentor_history(response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    return _history(db, user.id, 50)


@router.delete("/history")
def clear_history(user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    empty_conversations(db, user.id)
    db.commit()
    return {"ok": True}


def _contents(db: Session, user_id: int, question: str, evaluation_id: int | None,
              auto_context: bool, history: list[MentorTurn]) -> str:
    profile = load_profile(db, user_id)
    client_id = f"user-{user_id}"
    if auto_context and evaluation_id is None:
        query = select(AnalysisRecord.id).where(
            AnalysisRecord.client_id == client_id, AnalysisRecord.kind == "evaluation",
        )
        if profile.field_id:
            query = query.where(AnalysisRecord.field_id == profile.field_id)
        evaluation_id = db.scalar(query.order_by(AnalysisRecord.id.desc()).limit(1))

    specialty = ROLES.get(profile.field_id, {})
    profile_context = {
        "field": specialty.get("name"),
        "role": specialty.get("role"),
        "education": profile.education,
        "interests": profile.interests,
        "skills": profile.skills,
    }
    context = {"profile": {key: value for key, value in profile_context.items() if value}}
    if specialty and evaluation_id is None:
        context["profile"]["required_skills"] = specialty["required_skills"]
    if evaluation_id is not None:
        evaluation = load_evaluation(db, client_id, evaluation_id)
        if specialty and profile.field_id != evaluation.field_id:
            context["profile"]["required_skills"] = specialty["required_skills"]
        plan = load_saved_roadmap(db, client_id, evaluation_id, evaluation)
        context["evaluation"] = {
            "field": evaluation.field_name,
            "categories": {item.key: item.score for item in evaluation.categories},
            "skills": [{"skill": gap.skill, "status": gap.status, "tier": gap.tier}
                       for gap in plan.career_gap.skills[:24]],
        }
        checked = set(plan.completed_task_ids)
        phases = []
        for phase in plan.roadmap:
            # Group by current day, including custom tasks moved between phases.
            # Only aggregate progress and timing may leave the workspace.
            if plan.workspace:
                _, _, start, end = PHASES[phase.key]
                tasks = [task for task in plan.workspace.tasks if start <= task.day <= end and not task.skipped]
                pending = [task.day for task in tasks if not task.completed]
            else:
                tasks = phase.tasks
                pending = [task.week for index, task in enumerate(tasks)
                           if f"{phase.key}-{index}" not in checked]
            phases.append({
                "name": phase.label,
                "days": phase.days,
                "total": len(tasks),
                "completed": len(tasks) - len(pending),
                "next_period": min(pending, default=None),
            })
        context["plan"] = {
            "format": plan.format,
            "phases": phases,
        }
        if plan.workspace:
            context["plan"]["paused"] = plan.workspace.paused
            if plan.workspace.schedule:
                today = datetime.now(timezone.utc).date()
                context["plan"]["elapsed_days"] = max(0, (today - plan.workspace.schedule.start_date).days)
    return encode_context({
        "context": context, "history": [turn.model_dump() for turn in history],
        "question": question,
    })


async def _generate(contents: str, request: Request | None) -> MentorReply:
    if request is None:
        return await generate_structured(MENTOR, contents)

    async def watch_disconnect():
        while True:
            if (await request.receive())["type"] == "http.disconnect":
                return

    generation = asyncio.create_task(generate_structured(MENTOR, contents))
    disconnect = asyncio.create_task(watch_disconnect())
    try:
        done, _ = await asyncio.wait((generation, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if disconnect in done:
            raise HTTPException(499, "Sorğu dayandırıldı.")
        return generation.result()
    finally:
        for task in (generation, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.gather(generation, disconnect, return_exceptions=True)


async def _ask(db: Session, user_id: int, identifier: int, question: str, *,
               request: Request | None = None, message_id: int | None = None,
               legacy_evaluation_id: int | None = None) -> dict:
    if message_id is None:
        moderate(question)
    if identifier == 0:
        lock_account(db, user_id)
    thread = conversation(db, user_id, identifier, create_default=True)
    saved = (thread.id, thread.revision)
    if message_id is not None:
        previous, _ = message_in(db, user_id, identifier, message_id)
        question = previous.question
        moderate(question)
    evaluation_id = thread.evaluation_id if thread.context_mode == "saved" else None
    if thread.context_mode == "auto":
        evaluation_id = legacy_evaluation_id
    policy = policy_for(db, user_id)
    contents = _contents(db, user_id, question, evaluation_id, thread.context_mode == "auto",
                         _history(db, user_id, 3, identifier, thread.context_after, message_id))
    # Commit only the initial default-conversation row and release locks before provider I/O.
    db.commit()
    reply = await _generate(contents, request)
    # Search links are generated from the query, not invented citations or results.
    if re.search(r"\b(axtar\w*|tap\w*|link\w*|mənbə\w*|resurs\w*|video\w*|search|find|source|youtube|найди|ссылка)\b", question, re.I):
        query = question[:300]
        links = "\n\nAxtarış linkləri (nəticələri özün yoxla):\n" + \
            "Google: https://www.google.com/search?" + urlencode({"q": query}) + "\n" + \
            "YouTube: https://www.youtube.com/results?" + urlencode({"search_query": query})
        reply = MentorReply(answer=reply.answer[:6000-len(links)] + links)
    ensure_current_policy(db, user_id, policy, writing=True)
    db.expire_all()
    current = conversation(db, user_id, identifier)
    if current is None or (current.id, current.revision) != saved:
        raise HTTPException(409, "Söhbət dəyişib. Yenilə və təkrar cəhd et.")
    if message_id is None:
        message = MentorMessage(user_id=user_id, question=question, answer=reply.answer)
        db.add(message)
        db.flush()
        meta = MentorMessageMeta(message_id=message.id, conversation_id=identifier or None)
        db.add(meta)
    else:
        message, meta = message_in(db, user_id, identifier, message_id)
        message.answer = reply.answer
        if meta:
            meta.rating = None
            meta.reported = False
    current.revision += 1
    current.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    result = serialize_turn(message, meta)
    db.commit()
    return result


@router.post("", response_model=MentorReply, dependencies=[Depends(provider_budget_scope)])
async def ask_mentor(payload: MentorRequest, user: User = Depends(current_user), db: Session = Depends(get_db)):
    turn = await _ask(db, user.id, 0, payload.question, legacy_evaluation_id=payload.evaluation_id)
    return MentorReply(answer=turn["answer"])


@router.get("/conversations")
def list_conversations(q: str = Query("", max_length=120), user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    query = select(MentorConversation).where(MentorConversation.user_id == user.id, MentorConversation.is_default.is_(None))
    default = conversation(db, user.id, 0)
    term = q.strip()
    include_default = True
    if term:
        matched = select(MentorMessageMeta.conversation_id).join(
            MentorMessage, MentorMessage.id == MentorMessageMeta.message_id,
        ).where(MentorMessage.user_id == user.id, or_(
            MentorMessage.question.icontains(term, autoescape=True), MentorMessage.answer.icontains(term, autoescape=True),
        ))
        query = query.where(or_(MentorConversation.title.icontains(term, autoescape=True), MentorConversation.id.in_(matched)))
        default_match = turns(user.id, 0).where(or_(MentorMessage.question.icontains(term, autoescape=True),
                                                  MentorMessage.answer.icontains(term, autoescape=True)))
        include_default = term.casefold() in (default.title if default else DEFAULT_TITLE).casefold() or bool(
            db.execute(default_match.limit(1)).first(),
        )
    rows = db.scalars(query.order_by(MentorConversation.updated_at.desc(), MentorConversation.id.desc())
                     .limit(MAX_CONVERSATIONS)).all()
    return ([serialize_conversation(default)] if include_default else []) + [serialize_conversation(row) for row in rows]


@router.post("/conversations", status_code=201)
def start_conversation(payload: ConversationTitle, user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    count = db.scalar(select(func.count()).select_from(MentorConversation).where(
        MentorConversation.user_id == user.id, MentorConversation.is_default.is_(None),
    ))
    if count >= MAX_CONVERSATIONS:
        raise HTTPException(422, "Ən çox 50 ayrıca söhbət saxlamaq olar.")
    row = MentorConversation(user_id=user.id, title=payload.title)
    db.add(row)
    db.flush()
    result = serialize_conversation(row)
    db.commit()
    return result


@router.get("/conversations/{identifier}")
def open_conversation(identifier: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = conversation(db, user.id, identifier)
    records = db.execute(turns(user.id, identifier).order_by(MentorMessage.id.desc()).limit(50)).all()
    return {**serialize_conversation(row), "turns": serialize_turns(reversed(records))}


@router.get("/conversations/{identifier}/export")
def export_conversation(identifier: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = conversation(db, user.id, identifier)
    records = db.execute(turns(user.id, identifier).order_by(MentorMessage.id)).all()
    return {**serialize_conversation(row), "turns": serialize_turns(records)}


@router.patch("/conversations/{identifier}")
def rename_conversation(identifier: int, payload: ConversationTitle, user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    lock_account(db, user.id)
    row = conversation(db, user.id, identifier, create_default=True)
    row.title = payload.title
    result = serialize_conversation(row)
    db.commit()
    return result


@router.put("/conversations/{identifier}/context")
def select_context(identifier: int, payload: ConversationContext, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    lock_account(db, user.id)
    row = conversation(db, user.id, identifier, create_default=True)
    if payload.evaluation_id is not None:
        load_evaluation(db, f"user-{user.id}", payload.evaluation_id)
    row.context_mode = payload.mode
    row.evaluation_id = payload.evaluation_id
    row.revision += 1
    result = serialize_conversation(row)
    db.commit()
    return result


@router.delete("/conversations/{identifier}/context")
def reset_context(identifier: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    row = conversation(db, user.id, identifier, create_default=True)
    last = db.scalar(turns(user.id, identifier).with_only_columns(
        func.max(MentorMessage.id), maintain_column_froms=True,
    ))
    row.context_after = last or 0
    row.revision += 1
    result = serialize_conversation(row)
    db.commit()
    return result


@router.delete("/conversations/{identifier}")
def remove_conversation(identifier: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    lock_account(db, user.id)
    row = conversation(db, user.id, identifier)
    ids = db.scalars(turns(user.id, identifier).with_only_columns(MentorMessage.id, maintain_column_froms=True)).all()
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        db.execute(delete(MentorMessageMeta).where(MentorMessageMeta.message_id.in_(batch)))
        db.execute(delete(MentorMessage).where(MentorMessage.user_id == user.id, MentorMessage.id.in_(batch)))
    if row:
        db.delete(row)
    db.commit()
    return {"ok": True}


async def _scoped_question(request: Request, db: Session, user_id: int, identifier: int,
                           question: str, message_id: int | None = None, evaluation_id: int | None = None):
    key = (user_id, identifier)
    pending = request.app.state.mentor_pending
    if key in pending:
        raise HTTPException(409, "Bu söhbətdə cavab hazırlanır.")
    pending.add(key)
    try:
        return await _ask(db, user_id, identifier, question, message_id=message_id, request=request,
                          legacy_evaluation_id=evaluation_id)
    finally:
        pending.discard(key)


@router.post("/conversations/{identifier}/messages", dependencies=[Depends(provider_budget_scope)])
async def send_message(identifier: int, payload: MentorRequest, request: Request, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    return await _scoped_question(request, db, user.id, identifier, payload.question,
                                  evaluation_id=payload.evaluation_id)


@router.post("/conversations/{identifier}/messages/{message_id}/regenerate", dependencies=[Depends(provider_budget_scope)])
async def regenerate_message(identifier: int, message_id: int, request: Request, user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    # This action has no payload. Consume its request event before watching for disconnects.
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(422, "Bu əməliyyat sorğu məzmunu qəbul etmir.")
    return await _scoped_question(request, db, user.id, identifier, "", message_id)


def _editable_metadata(db: Session, user_id: int, identifier: int, message_id: int):
    lock_account(db, user_id)
    conversation(db, user_id, identifier)
    message, meta = message_in(db, user_id, identifier, message_id)
    if meta is None:
        meta = MentorMessageMeta(message_id=message.id, reported=False)
        db.add(meta)
    return message, meta


@router.put("/conversations/{identifier}/messages/{message_id}/rating")
def rate_message(identifier: int, message_id: int, payload: MentorRating, user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    message, meta = _editable_metadata(db, user.id, identifier, message_id)
    meta.rating = {"up": 1, "down": -1, "clear": None}[payload.value]
    result = serialize_turn(message, meta)
    db.commit()
    return result


@router.post("/conversations/{identifier}/messages/{message_id}/report")
def report_message(identifier: int, message_id: int, payload: MentorReport, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    message, meta = _editable_metadata(db, user.id, identifier, message_id)
    if not meta.reported:
        db.add(SupportRequest(kind="feedback", email=None, message=f"AI Mentor: {payload.reason}"))
        meta.reported = True
    result = serialize_turn(message, meta)
    db.commit()
    return result
