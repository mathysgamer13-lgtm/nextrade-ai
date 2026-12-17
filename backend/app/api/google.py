"""Connexion avec Google : code d'autorisation, PKCE, état et nonce. Aucun jeton Google n'est conservé.

Le jeton d'identité est reçu directement de Google, par une connexion chiffrée authentifiée par notre secret : conformément à
OpenID Connect (Core, 3.1.3.7), cette provenance remplace la vérification de signature. Émetteur, destinataire, durée et nonce sont contrôlés.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..app_settings import load
from ..config import get_settings
from ..db import get_db, utcnow
from ..abonnement import welcome
from ..models import Invitation, User
from ..notify import notify
from ..security import COOKIE, audit, client_ip, constant_equal, create_session, user_from_token
from ..tenant import OWNER_ID, acting
from .auth import set_cookie

router = APIRouter(prefix="/api/auth/google", tags=["compte"])
log = logging.getLogger("nextrade.google")
FLOW = "nt_google"
AUTHORIZE, TOKEN = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class Refused(Exception):
    """Motif court transmis à l'écran de connexion."""


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(t: str) -> bytes:
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))


def _sign(payload: str) -> str:
    return hmac.new(get_settings().secret_key.encode(), b"google:" + payload.encode(), hashlib.sha256).hexdigest()


def redirect_uri() -> str:
    return get_settings().site_url + "/api/auth/google/callback"


@router.get("/start", include_in_schema=False)
def start(request: Request, s: Session = Depends(get_db)):
    c = get_settings()
    if not c.google_enabled:
        raise HTTPException(404, "Connexion Google non configurée")
    u = user_from_token(s, request.cookies.get(COOKIE))
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    flow = _b64(json.dumps({"s": state, "n": nonce, "v": verifier, "t": int(time.time()), "u": u.id if u else None}).encode())
    q = {"client_id": c.google_client_id.strip(), "redirect_uri": redirect_uri(), "response_type": "code", "scope": "openid email profile", "state": state, "nonce": nonce,
         "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256", "prompt": "select_account"}
    r = RedirectResponse(f"{AUTHORIZE}?{urlencode(q)}", 302)
    r.set_cookie(FLOW, f"{flow}.{_sign(flow)}", max_age=600, httponly=True, secure=c.is_production, samesite="lax", path="/api/auth/google")
    return r


def _flow(request: Request, state: str) -> dict:
    flow, _, sig = (request.cookies.get(FLOW) or "").partition(".")
    if not flow or not constant_equal(sig, _sign(flow)):
        raise Refused("expiree")
    d = json.loads(_unb64(flow))
    if time.time() - d["t"] > 600 or not constant_equal(d["s"], state):
        raise Refused("expiree")
    return d


def fetch_claims(code: str, verifier: str) -> dict:
    c = get_settings()
    r = httpx.post(TOKEN, data={"code": code, "client_id": c.google_client_id.strip(), "client_secret": c.google_client_secret.strip(), "redirect_uri": redirect_uri(),
                                "grant_type": "authorization_code", "code_verifier": verifier}, timeout=15)
    if r.status_code != 200:
        log.warning("Google refuse l'échange : %s %s", r.status_code, r.json().get("error") if "json" in r.headers.get("content-type", "") else "")
        raise Refused("configuration" if r.status_code in (400, 401) else "indisponible")
    return json.loads(_unb64(r.json()["id_token"].split(".")[1]))


def _check(cl: dict, nonce: str) -> None:
    if cl.get("iss") not in ISSUERS or cl.get("aud") != get_settings().google_client_id.strip() or cl.get("exp", 0) < time.time() - 60:
        raise Refused("jeton")
    if not constant_equal(str(cl.get("nonce", "")), nonce) or not cl.get("sub"):
        raise Refused("jeton")
    if cl.get("email_verified") not in (True, "true") or not cl.get("email"):
        raise Refused("email")


def _account(s: Session, cl: dict, linking: User | None) -> tuple[User, bool]:
    """Compte correspondant à l'identité Google. Rend aussi True si le compte vient d'être créé."""
    sub, email, name = str(cl["sub"]), cl["email"].strip().lower()[:254], str(cl.get("name") or "")[:80]
    known = s.scalar(select(User).where(User.google_sub == sub))
    if linking:
        if known and known.id != linking.id:
            raise Refused("deja_lie")
        linking.google_sub, linking.name = sub, linking.name or name
        return linking, False
    if known:
        known.name = known.name or name
        return known, False
    same = s.scalar(select(User).where(User.email == email))
    if same:
        # Google n'est l'autorité que de ses propres adresses. Pour les autres, une liaison depuis le compte déjà ouvert est exigée.
        if same.google_sub or not (email.endswith("@gmail.com") or cl.get("hd")):
            raise Refused("liaison")
        same.google_sub, same.name = sub, same.name or name
        return same, False
    if not s.get(User, OWNER_ID):
        raise Refused("installation")
    with acting(OWNER_ID):
        access = load(s, "access")
    inv = s.get(Invitation, email)
    if not inv and not access.open:
        raise Refused("invitation")
    if (s.scalar(select(func.count()).select_from(User)) or 0) > access.max_members:
        raise Refused("complet")
    u = User(id=(s.scalar(select(func.max(User.id))) or 1) + 1, email=email, name=name, google_sub=sub, role="member", preferences={})
    s.add(u)
    s.flush()
    if inv:
        inv.used_at = utcnow()
    welcome(s, u)
    return u, True


@router.get("/callback", include_in_schema=False)
def callback(request: Request, state: str = "", code: str = "", error: str = "", s: Session = Depends(get_db)):
    ip = client_ip(request)
    try:
        if not get_settings().google_enabled:
            raise Refused("configuration")
        flow = _flow(request, state)
        if error or not code:
            raise Refused("annulee")
        try:
            cl = fetch_claims(code, flow["v"])
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            log.warning("Google injoignable : %s", type(e).__name__)
            raise Refused("indisponible") from e
        _check(cl, flow["n"])
        now_ = user_from_token(s, request.cookies.get(COOKIE))
        linking = now_ if now_ and now_.id == flow["u"] else None
        u, new = _account(s, cl, linking)
    except Refused as e:
        audit(s, "Google", "connexion.google_refusee", {"motif": str(e)}, ip)
        r = RedirectResponse(f"/?connexion={e}", 302)
    else:
        u.last_login_at = utcnow()
        audit(s, u.email, "compte.creation_google" if new else "compte.google_lie" if linking else "connexion.google", ip=ip)
        r = RedirectResponse("/parametres?connexion=liee" if linking else "/", 302)
        if not linking:
            set_cookie(r, create_session(s, u, request.headers.get("user-agent", "")))
        if new:
            s.commit()
            with acting(OWNER_ID):
                notify("engine", "Nouveau membre", f"{u.name or u.email} a rejoint votre installation.", "/comptes")
    r.delete_cookie(FLOW, path="/api/auth/google")
    return r
