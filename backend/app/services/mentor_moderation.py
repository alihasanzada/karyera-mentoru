"""Account-scoped, persistent 24-hour mentor moderation."""
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.db.database import upsert
from app.db.db_models import MentorBlock

# Whole words, not substring matches (e.g. a normal word containing "ass").
_WORDS = frozenset("""
axmaq axmaqsan gic gicsən gijdıllaq gijdillaq səfeh səfehsən
qəhbə qehbe sikdir siktir sikim amcıq amciq götvern daşşaq dassaq
orospu salak aptal gerizekalı amk
fuck fucking fucker shit bullshit bitch asshole motherfucker dickhead idiot moron
сука блядь блять хуй пизда мудак ебать дебил идиот
""".split())
_TRANSLATE = str.maketrans({"ı": "i", "İ": "i", "ə": "e", "ö": "o", "ü": "u", "ş": "s", "ç": "c", "ğ": "g"})


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if unicodedata.category(c) != "Cf").translate(_TRANSLATE)


_NORMALIZED_WORDS = {_normalize(word) for word in _WORDS}


def contains_abuse(text: str) -> bool:
    raw = unicodedata.normalize("NFKC", text).casefold()
    normalized = _normalize(raw)
    # Keep ambiguous Azerbaijani/Turkish spellings exact, not English "got" or "pic".
    return (any(token in {"göt", "piç"} for token in re.findall(r"[^\W_]+", raw))
            or any(token in _NORMALIZED_WORDS for token in re.findall(r"[^\W_]+", normalized)))


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _blocked(until: datetime, now: datetime) -> HTTPException:
    seconds = max(1, int((until - now).total_seconds()) + 1)
    return HTTPException(403, "Xəbərdarlıq: təhqir və söyüşə görə AI Mentor 24 saatlıq bloklanıb. "
                         f"Blokun bitmə vaxtı: {until.replace(tzinfo=timezone.utc).isoformat()}.",
                         headers={"Retry-After": str(seconds), "Cache-Control": "no-store"})


def moderate(db: Session, user_id: int, question: str) -> None:
    now = _now()
    block = db.get(MentorBlock, user_id)
    if block and block.blocked_until > now:
        raise _blocked(block.blocked_until, now)
    if not contains_abuse(question):
        return
    until = now + timedelta(days=1)
    statement = upsert(db.get_bind(), MentorBlock).values(user_id=user_id, blocked_until=until)
    db.execute(statement.on_conflict_do_update(index_elements=["user_id"],
               set_={"blocked_until": until}, where=MentorBlock.blocked_until <= now))
    db.commit()
    raise _blocked(until, now)
