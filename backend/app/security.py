from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db, utcnow
from .models import AuditLog, LoginAttempt, User, UserSession
from .tenant import set_uid

COOKIE = "nt_session"
# Paramètres adaptés à une instance de 512 Mo (recommandation minimale OWASP : 19 Mo, 2 itérations).
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
_DUMMY = _hasher.hash("valeur-inutilisee")
MAX_ATTEMPTS = 6
WINDOW = timedelta(minutes=15)


def hash_password(p: str) -> str:
    return _hasher.hash(p)


def verify_password(hash_: str | None, p: str) -> bool:
    """Temps comparable que le compte existe ou non."""
    try:
        ok = _hasher.verify(hash_ or _DUMMY, p)
        return ok and hash_ is not None
    except (Argon2Error, InvalidHashError):
        return False


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def constant_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def client_ip(request: Request) -> str:
    # Render place l'adresse du client en tête de X-Forwarded-For ; elle ne sert qu'à limiter les essais.
    fwd = request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?"))[:60]


def check_rate(s: Session, *keys: str) -> None:
    since = utcnow() - WINDOW
    s.execute(delete(LoginAttempt).where(LoginAttempt.at < since))
    for k in keys:
        n = s.scalar(select(func.count()).select_from(LoginAttempt).where(LoginAttempt.key == k))
        if (n or 0) >= MAX_ATTEMPTS:
            raise HTTPException(429, "Trop d'essais. Réessayez dans 15 minutes.")


def record_failure(s: Session, *keys: str) -> None:
    for k in keys:
        s.add(LoginAttempt(key=k))
    s.commit()


def create_session(s: Session, user: User, user_agent: str) -> str:
    token = secrets.token_urlsafe(32)
    s.execute(delete(UserSession).where(UserSession.expires_at < utcnow()))
    s.add(
        UserSession(
            token_hash=digest(token),
            user_id=user.id,
            expires_at=utcnow() + timedelta(days=get_settings().session_days),
            user_agent=user_agent[:200],
        )
    )
    return token


def user_from_token(s: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = s.get(UserSession, digest(token))
    if not row or row.expires_at < utcnow():
        return None
    if utcnow() - row.last_seen_at > timedelta(hours=1):
        row.last_seen_at = utcnow()
    return s.get(User, row.user_id)


def _session_user(request: Request, s: Session = Depends(get_db)) -> User:
    user = user_from_token(s, request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Connexion requise")
    return user


async def current_user(request: Request, user: User = Depends(_session_user)) -> User:
    """Désigne le compte pour toute la suite de la requête. Fonction asynchrone : le contexte ainsi fixé est transmis à la route.
    Sans abonnement actif, le compte passe en lecture seule."""
    from .abonnement import gate
    gate(request, user)
    set_uid(user.id)
    return user


def owner_only(user: User = Depends(current_user)) -> User:
    if user.role != "owner":
        raise HTTPException(403, "Réservé au propriétaire")
    return user


def require_engine_token(authorization: str = Header(default="")) -> None:
    expected = "Bearer " + get_settings().engine_token
    if not constant_equal(authorization, expected):
        raise HTTPException(401, "Jeton moteur invalide")


def audit(s: Session, actor: str, action: str, detail: dict | None = None, ip: str = "") -> None:
    s.add(AuditLog(actor=actor[:120], action=action, detail=detail or {}, ip=ip))
