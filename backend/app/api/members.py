"""Comptes des autres personnes. Le propriétaire gère les accès ; il ne voit ni leurs positions, ni leurs transactions."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..app_settings import AccessSettings, load, save
from ..config import get_settings
from ..db import Base, get_db
from ..models import Decision, Invitation, MemoryEvent, Portfolio, User, UserSession
from ..security import COOKIE, audit, current_user, owner_only
from ..tenant import OWNER_ID, Personal, acting
from .google import redirect_uri

router = APIRouter(prefix="/api", tags=["comptes"])
iso = lambda d: d.isoformat() if d else None  # noqa: E731


def erase(s: Session, uid: int) -> None:
    """Efface un compte et tout ce qui lui appartient."""
    if uid == OWNER_ID:
        raise HTTPException(409, "Le compte propriétaire ne peut pas être supprimé")
    with acting(uid):
        s.execute(delete(Decision))  # avant les transactions, auxquelles elles renvoient
        for m in Base.registry.mappers:
            if issubclass(m.class_, Personal):
                s.execute(delete(m.class_))
        s.execute(delete(MemoryEvent).where(MemoryEvent.user_id == uid))
    for m, col in ((Portfolio, Portfolio.id), (UserSession, UserSession.user_id), (User, User.id)):
        s.execute(delete(m).where(col == uid))


@router.get("/members")
def members(s: Session = Depends(get_db), u: User = Depends(owner_only)):
    ai = dict(s.execute(select(Portfolio.id, Portfolio.ai_enabled)).all())
    return {"google_enabled": get_settings().google_enabled, "redirect_uri": redirect_uri(), "origin": get_settings().site_url, "access": load(s, "access").model_dump(),
            "members": [{"id": m.id, "email": m.email, "name": m.name, "role": m.role, "google": bool(m.google_sub), "created_at": iso(m.created_at),
                         "last_login_at": iso(m.last_login_at), "ai_enabled": ai.get(m.id, False)} for m in s.scalars(select(User).order_by(User.id))],
            "invitations": [{"email": i.email, "created_at": iso(i.created_at)} for i in s.scalars(select(Invitation).where(Invitation.used_at.is_(None)).order_by(Invitation.created_at))]}


class Email(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


@router.post("/members/invitations")
def invite(body: Email, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    if s.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(409, "Cette personne a déjà un compte")
    if len(list(s.scalars(select(Invitation.email).where(Invitation.used_at.is_(None))))) >= 50:
        raise HTTPException(409, "Trop d'invitations en attente")
    row = s.get(Invitation, body.email)
    if row:
        row.used_at = None
    else:
        s.add(Invitation(email=body.email))
    audit(s, u.email, "membre.invitation", {"email": body.email})
    return {"ok": True}


@router.post("/members/invitations/revoke")
def revoke(body: Email, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    s.execute(delete(Invitation).where(Invitation.email == body.email))
    audit(s, u.email, "membre.invitation_retiree", {"email": body.email})
    return {"ok": True}


@router.put("/members/access")
def access(body: AccessSettings, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    save(s, "access", body)
    audit(s, u.email, "membre.acces", body.model_dump())
    return body


@router.delete("/members/{uid}")
def remove(uid: int, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    m = s.get(User, uid)
    if m is None:
        raise HTTPException(404, "Compte introuvable")
    email = m.email
    erase(s, uid)
    s.execute(delete(Invitation).where(Invitation.email == email))
    audit(s, u.email, "membre.suppression", {"email": email})
    return {"ok": True}


class Goodbye(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["SUPPRIMER MON COMPTE"]


@router.post("/auth/delete")
def delete_me(body: Goodbye, response: Response, s: Session = Depends(get_db), u: User = Depends(current_user)):
    email = u.email
    erase(s, u.id)
    s.execute(delete(Invitation).where(Invitation.email == email))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}
