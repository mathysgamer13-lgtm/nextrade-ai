"""Abonnements : essai, mois offerts par le propriétaire, paiement par Stripe.

Le propriétaire a tout, sans payer. Sans abonnement actif, un compte reste lisible mais ne peut plus rien changer,
et l'IA cesse d'acheter et de vendre pour lui ; les stops de ses positions restent surveillés.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .app_settings import Plans, Tier, load
from .config import get_settings
from .db import utcnow
from .models import ChatMessage, PlanGift, User
from .tenant import OWNER_ID, acting

log = logging.getLogger("nextrade.abonnement")
TIERS = ("essentiel", "pro", "elite")
MONTH = timedelta(days=30)
# Ce qu'un compte sans abonnement peut encore faire : se connecter, payer, lire et effacer ses données.
OPEN = ("/api/auth", "/api/billing", "/api/push", "/api/notifications")


def plans(s: Session) -> Plans:
    with acting(OWNER_ID):
        return load(s, "plans")


def active(u: User) -> bool:
    return u.role == "owner" or (u.plan in TIERS and u.plan_until is not None and u.plan_until > utcnow())


def tier(s: Session, u: User) -> Tier | None:
    if u.role == "owner":
        return Tier(name="Propriétaire", price_eur=0.5, messages=5000, backtest=True, capital=True)
    return getattr(plans(s), u.plan) if active(u) else None


def status(s: Session, u: User) -> dict:
    t = tier(s, u)
    return {"active": t is not None, "owner": u.role == "owner", "plan": "owner" if u.role == "owner" else u.plan if t else "", "name": t.name if t else "",
            "until": u.plan_until.isoformat() if t and u.role != "owner" and u.plan_until else None, "source": u.plan_source if t else "",
            "messages": t.messages if t else 0, "backtest": bool(t and t.backtest), "capital": bool(t and t.capital), "trial_used": u.trial_used, "stripe": bool(u.stripe_sub),
            "payments": stripe_ready()}


def grant(u: User, plan: str, until: datetime, source: str) -> None:
    """Prolonge l'accès sans jamais raccourcir un accès déjà acquis."""
    if plan not in TIERS:
        raise ValueError(plan)
    keep = u.plan_until if active(u) and u.plan_until and u.plan_until > until else None
    u.plan, u.plan_until, u.plan_source = plan, keep or until, source if not keep else u.plan_source


def gift(u: User, plan: str, months: int) -> None:
    base = u.plan_until if active(u) and u.plan_until else utcnow()
    u.plan, u.plan_until, u.plan_source = plan, base + months * MONTH, "cadeau"


def welcome(s: Session, u: User) -> None:
    """À la création d'un compte : mois offerts en attente, sinon essai gratuit (une seule fois par adresse)."""
    g = s.get(PlanGift, u.email)
    if g:
        gift(u, g.plan, g.months)
        s.delete(g)
        return
    days = plans(s).trial_days
    if days and not u.trial_used:
        u.plan, u.plan_until, u.plan_source, u.trial_used = "pro", utcnow() + timedelta(days=days), "essai", True


def gate(request: Request, u: User) -> None:
    """Lecture seule sans abonnement."""
    if request.method in ("GET", "HEAD", "OPTIONS") or active(u):
        return
    path = request.url.path
    if path.startswith(OPEN) or (path == "/api/chat" and request.method == "DELETE"):
        return
    raise HTTPException(402, "Votre abonnement est terminé : le compte est en lecture seule. Choisissez une formule dans Abonnement.")


def check_messages(s: Session, u: User) -> None:
    t = tier(s, u)
    if t is None:
        raise HTTPException(402, "Parler à l'IA demande un abonnement.")
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    n = s.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.role == "moi", ChatMessage.at >= day)) or 0
    if n >= t.messages:
        raise HTTPException(429, f"Vous avez envoyé vos {t.messages} messages du jour. La formule supérieure en permet plus." if u.plan != "elite" else f"Limite de {t.messages} messages par jour atteinte.")


def require(s: Session, u: User, feature: str) -> None:
    t = tier(s, u)
    if not (t and getattr(t, feature)):
        raise HTTPException(402, {"backtest": "Le backtesting est inclus dans les formules Pro et Élite.", "capital": "Choisir son capital de départ est réservé à la formule Élite."}[feature])


# --- Stripe ----------------------------------------------------------------------------------
API = "https://api.stripe.com/v1"


def stripe_ready() -> bool:
    c = get_settings()
    return bool(c.stripe_secret_key and c.stripe_webhook_secret)


def _flat(d: dict, pre: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in d.items():
        key = f"{pre}[{k}]" if pre else k
        if isinstance(v, dict):
            out |= _flat(v, key)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                out |= _flat(x, f"{key}[{i}]") if isinstance(x, dict) else {f"{key}[{i}]": str(x)}
        elif v is not None:
            out[key] = str(v).lower() if isinstance(v, bool) else str(v)
    return out


def stripe(method: str, path: str, data: dict | None = None) -> dict:
    r = httpx.request(method, API + path, data=_flat(data or {}), timeout=20, auth=(get_settings().stripe_secret_key, ""))
    if r.status_code >= 400:
        msg = (r.json().get("error") or {}).get("message", "") if "json" in r.headers.get("content-type", "") else ""
        log.warning("Stripe %s %s : %s %s", method, path, r.status_code, msg)
        raise HTTPException(502, "Le service de paiement a refusé la demande" + (f" : {msg}" if msg else ""))
    return r.json()


def checkout(s: Session, u: User, plan: str, site: str) -> str:
    if not stripe_ready():
        raise HTTPException(503, "Le paiement n'est pas encore branché. Le propriétaire peut vous offrir des mois en attendant.")
    t = getattr(plans(s), plan)
    d = {"mode": "subscription", "success_url": site + "/abonnement?paye=1", "cancel_url": site + "/abonnement", "client_reference_id": u.id, "allow_promotion_codes": True,
         "locale": "fr", "line_items": [{"quantity": 1, "price_data": {"currency": "eur", "unit_amount": round(t.price_eur * 100), "recurring": {"interval": "month"},
                                                                       "product_data": {"name": f"NEXTRADE AI {t.name}"}}}],
         "metadata": {"uid": u.id, "plan": plan}, "subscription_data": {"metadata": {"uid": u.id, "plan": plan}}}
    d |= {"customer": u.stripe_customer} if u.stripe_customer else {"customer_email": u.email}
    return stripe("POST", "/checkout/sessions", d)["url"]


def portal(u: User, site: str) -> str:
    if not (stripe_ready() and u.stripe_customer):
        raise HTTPException(409, "Aucun abonnement payé à gérer")
    return stripe("POST", "/billing_portal/sessions", {"customer": u.stripe_customer, "return_url": site + "/abonnement"})["url"]


def verify(payload: bytes, header: str, tolerance: int = 300) -> None:
    parts = dict(x.split("=", 1) for x in header.split(",") if "=" in x)
    sigs = [x.split("=", 1)[1] for x in header.split(",") if x.startswith("v1=")]
    t = parts.get("t", "")
    if not t.isdigit() or abs(time.time() - int(t)) > tolerance:
        raise HTTPException(400, "Signature expirée")
    good = hmac.new(get_settings().stripe_webhook_secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(good, x) for x in sigs):
        raise HTTPException(400, "Signature invalide")


def _end(sub: dict) -> datetime:
    ts = sub.get("current_period_end") or max((i.get("current_period_end") or 0 for i in (sub.get("items") or {}).get("data", [])), default=0)
    return datetime.fromtimestamp(ts, UTC) + timedelta(hours=12)  # marge le temps que le renouvellement soit encaissé


def apply_subscription(s: Session, sub: dict) -> None:
    meta = sub.get("metadata") or {}
    u = s.scalar(select(User).where(User.stripe_sub == sub["id"])) or (s.get(User, int(meta["uid"])) if str(meta.get("uid", "")).isdigit() else None)
    if u is None or u.role == "owner":
        return
    if sub.get("customer"):
        u.stripe_customer = sub["customer"]
    if sub["status"] in ("active", "trialing", "past_due"):
        if u.stripe_sub and u.stripe_sub != sub["id"]:
            _cancel(u.stripe_sub)  # changement de formule : l'ancien abonnement s'arrête, le reste est crédité
        u.stripe_sub = sub["id"]
        plan = meta.get("plan") if meta.get("plan") in TIERS else u.plan or "essentiel"
        u.plan, u.plan_until, u.plan_source = plan, max(_end(sub), u.plan_until if u.plan_source == "cadeau" and u.plan_until else _end(sub)), "stripe"
    elif sub["id"] == u.stripe_sub and sub["status"] in ("canceled", "unpaid", "incomplete_expired"):
        u.stripe_sub = ""
        if u.plan_source == "stripe":
            ended = sub.get("ended_at") or sub.get("canceled_at")
            u.plan_until = min(u.plan_until or utcnow(), datetime.fromtimestamp(ended, UTC) if ended else utcnow())


def _cancel(sub_id: str) -> None:
    try:
        stripe("DELETE", f"/subscriptions/{sub_id}", {"prorate": True})
    except HTTPException:
        log.warning("Ancien abonnement %s non annulé", sub_id)


def handle(s: Session, event: dict) -> None:
    obj, kind = event["data"]["object"], event["type"]
    if kind == "checkout.session.completed" and obj.get("subscription"):
        apply_subscription(s, stripe("GET", f"/subscriptions/{obj['subscription']}"))
    elif kind.startswith("customer.subscription."):
        apply_subscription(s, obj)
    elif kind == "invoice.paid":
        sid = obj.get("subscription") or ((obj.get("parent") or {}).get("subscription_details") or {}).get("subscription")
        if sid:
            apply_subscription(s, stripe("GET", f"/subscriptions/{sid}"))


def revoke(u: User) -> None:
    if u.stripe_sub and stripe_ready():
        _cancel(u.stripe_sub)
    u.stripe_sub, u.plan_until = "", utcnow()
