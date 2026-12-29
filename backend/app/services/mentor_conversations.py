from collections.abc import Iterable

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.db_models import MentorConversation, MentorMessage, MentorMessageMeta

DEFAULT_TITLE = "İlk söhbət"
MAX_CONVERSATIONS = 50


def conversation(db: Session, user_id: int, identifier: int, *, create_default: bool = False):
    query = select(MentorConversation).where(MentorConversation.user_id == user_id)
    if identifier == 0:
        row = db.scalar(query.where(MentorConversation.is_default.is_(True)))
        if row is None and create_default:
            row = MentorConversation(user_id=user_id, is_default=True, title=DEFAULT_TITLE)
            db.add(row)
            db.flush()
        return row
    row = db.scalar(query.where(MentorConversation.id == identifier, MentorConversation.is_default.is_(None)))
    if row is None:
        raise HTTPException(404, "Söhbət tapılmadı.")
    return row


def turns(user_id: int, identifier: int):
    scope = MentorMessageMeta.conversation_id.is_(None) if identifier == 0 else MentorMessageMeta.conversation_id == identifier
    return select(MentorMessage, MentorMessageMeta).outerjoin(
        MentorMessageMeta, MentorMessageMeta.message_id == MentorMessage.id,
    ).where(MentorMessage.user_id == user_id, scope)


def serialize_turn(message: MentorMessage, meta: MentorMessageMeta | None) -> dict:
    return {
        "id": message.id, "question": message.question, "answer": message.answer,
        "created_at": message.created_at.isoformat() + "Z",
        "rating": "up" if meta and meta.rating == 1 else "down" if meta and meta.rating == -1 else None,
        "reported": bool(meta and meta.reported),
    }


def serialize_conversation(row: MentorConversation | None) -> dict:
    return {
        "id": row.id if row and not row.is_default else 0,
        "title": row.title if row else DEFAULT_TITLE,
        "mode": row.context_mode if row else "auto",
        "evaluation_id": row.evaluation_id if row else None,
        "context_after": row.context_after if row else 0,
    }


def message_in(db: Session, user_id: int, identifier: int, message_id: int):
    row = db.execute(turns(user_id, identifier).where(MentorMessage.id == message_id)).one_or_none()
    if row is None:
        raise HTTPException(404, "Mesaj tapılmadı.")
    return row


def empty_conversations(db: Session, user_id: int) -> int:
    ids = select(MentorMessage.id).where(MentorMessage.user_id == user_id)
    db.execute(delete(MentorMessageMeta).where(MentorMessageMeta.message_id.in_(ids)))
    removed = db.execute(delete(MentorMessage).where(MentorMessage.user_id == user_id)).rowcount
    db.execute(delete(MentorConversation).where(MentorConversation.user_id == user_id))
    return removed


def serialize_turns(rows: Iterable) -> list[dict]:
    return [serialize_turn(message, meta) for message, meta in rows]
