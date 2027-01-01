"""Opt-in, expiring public links containing only the saved CV score."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets
import re

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.db_models import AnalysisRecord, ScoreShare
from app.deps import get_client_id

router = APIRouter(prefix="/api/score-share", tags=["Score share"])


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.post("/{record_id}", status_code=201)
def create_link(record_id: int, response: Response, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    record = db.scalar(select(AnalysisRecord).where(AnalysisRecord.id == record_id,
        AnalysisRecord.client_id == client_id, AnalysisRecord.kind == "evaluation").with_for_update())
    if record is None or record.score is None:
        raise HTTPException(404, "Nəticə tapılmadı.")
    token = secrets.token_urlsafe(32)
    expiry = now() + timedelta(days=30)
    db.execute(delete(ScoreShare).where(ScoreShare.expires_at <= now()))
    # Each analysis has at most one active public link; creating a new one revokes the old one.
    db.execute(delete(ScoreShare).where(ScoreShare.analysis_id == record_id))
    db.add(ScoreShare(token_hash=sha256(token.encode()).hexdigest(), analysis_id=record_id, expires_at=expiry))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expiry.isoformat() + "Z"}


@router.get("/{token}")
def read_link(token: str, response: Response, db: Session = Depends(get_db)):
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise HTTPException(404, "Paylaşım tapılmadı.")
    score = db.scalar(select(AnalysisRecord.score).join(ScoreShare, ScoreShare.analysis_id == AnalysisRecord.id)
                      .where(ScoreShare.token_hash == sha256(token.encode()).hexdigest(),
                             ScoreShare.expires_at > now(), AnalysisRecord.kind == "evaluation"))
    if score is None:
        raise HTTPException(404, "Paylaşımın müddəti bitib və ya silinib.")
    response.headers["Cache-Control"] = "no-store"
    return {"score": score}


@router.delete("/{record_id}")
def revoke_link(record_id: int, response: Response, client_id: str = Depends(get_client_id), db: Session = Depends(get_db)):
    owned = db.scalar(select(AnalysisRecord.id).where(AnalysisRecord.id == record_id,
                      AnalysisRecord.client_id == client_id).with_for_update())
    if owned is None:
        raise HTTPException(404, "Nəticə tapılmadı.")
    db.execute(delete(ScoreShare).where(ScoreShare.analysis_id == record_id))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"revoked": True}
