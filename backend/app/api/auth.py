from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..abonnement import status
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import User, UserSession
from ..security import (COOKIE, audit, check_rate, client_ip, constant_equal, create_session, current_user, digest, hash_password, record_failure,
                        user_from_token, verify_password)

router = APIRouter(prefix="/api/auth", tags=["compte"])


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=1, max_length=200)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


class Setup(Credentials):
    setup_token: str = Field(min_length=1, max_length=200)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_page: str = Field("/", pattern=r"^/[a-z]*$", max_length=30)
    chart_type: str = Field("candles", pattern="^(candles|line)$")
    chart_interval: str = Field("1d", pattern="^(15m|1h|4h|1d)$")
    show_averages: bool = True
    motion: bool = True
    hide_amounts: bool = False


def _strong(p: str) -> None:
    if len(p) < 12:
        raise HTTPException(422, "Le mot de passe doit contenir au moins 12 caractères")
    if len(set(p)) < 6:
        raise HTTPException(422, "Le mot de passe est trop répétitif")


def set_cookie(resp: Response, token: str) -> None:
    c = get_settings()
    resp.set_cookie(COOKIE, token, max_age=c.session_days * 86400, httponly=True, secure=c.is_production, samesite="lax", path="/")


@router.get("/state")
def state(request: Request, s: Session = Depends(get_db)):
    u = user_from_token(s, request.cookies.get(COOKIE))
    return {"needs_setup": not s.scalar(select(func.count()).select_from(User)), "authenticated": u is not None, "email": u.email if u else None,
            "name": u.name if u else None, "role": u.role if u else None, "google_linked": bool(u and u.google_sub), "has_password": bool(u and u.password_hash),
            "google_enabled": get_settings().google_enabled,
            "preferences": Preferences(**(u.preferences or {})).model_dump() if u else None, "plan": status(s, u) if u else None}


@router.post("/setup")
def setup(body: Setup, request: Request, response: Response, s: Session = Depends(get_db)):
    ip = client_ip(request)
    check_rate(s, f"setup:{ip}", "setup")
    if s.scalar(select(func.count()).select_from(User)):
        raise HTTPException(409, "Le compte propriétaire existe déjà")
    if not constant_equal(body.setup_token, get_settings().setup_token):
        record_failure(s, f"setup:{ip}", "setup")
        raise HTTPException(403, "Code d'installation incorrect")
    _strong(body.password)
    u = User(id=1, email=body.email, password_hash=hash_password(body.password), preferences={}, role="owner")  # id fixe : un seul propriétaire possible
    s.add(u)
    s.flush()
    audit(s, u.email, "compte.creation", ip=ip)
    set_cookie(response, create_session(s, u, request.headers.get("user-agent", "")))
    return {"email": u.email}


@router.post("/login")
def login(body: Credentials, request: Request, response: Response, s: Session = Depends(get_db)):
    ip = client_ip(request)
    keys = (f"ip:{ip}", f"mail:{body.email}"[:120])
    check_rate(s, *keys)
    u = s.scalar(select(User).where(User.email == body.email))
    if not verify_password(u.password_hash if u else None, body.password):
        audit(s, body.email, "connexion.echec", ip=ip)
        record_failure(s, *keys)
        raise HTTPException(401, "Adresse ou mot de passe incorrect")
    audit(s, u.email, "connexion.reussie", ip=ip)
    u.last_login_at = utcnow()
    set_cookie(response, create_session(s, u, request.headers.get("user-agent", "")))
    return {"email": u.email}


@router.post("/logout")
def logout(request: Request, response: Response, s: Session = Depends(get_db)):
    if tok := request.cookies.get(COOKIE):
        s.execute(delete(UserSession).where(UserSession.token_hash == digest(tok)))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/password")
def password(body: PasswordChange, request: Request, response: Response, s: Session = Depends(get_db), u: User = Depends(current_user)):
    key = f"mail:{u.email}"[:120]
    check_rate(s, key)
    if not u.password_hash:
        raise HTTPException(409, "Ce compte se connecte avec Google : il n'a pas de mot de passe")
    if not verify_password(u.password_hash, body.current):
        record_failure(s, key)
        raise HTTPException(403, "Mot de passe actuel incorrect")
    _strong(body.new)
    u.password_hash = hash_password(body.new)
    s.execute(delete(UserSession).where(UserSession.user_id == u.id))  # déconnecte tous les autres appareils
    set_cookie(response, create_session(s, u, request.headers.get("user-agent", "")))
    audit(s, u.email, "compte.mot_de_passe", ip=client_ip(request))
    return {"ok": True}


@router.put("/preferences")
def preferences(body: Preferences, s: Session = Depends(get_db), u: User = Depends(current_user)):
    u.preferences = body.model_dump()
    return u.preferences
