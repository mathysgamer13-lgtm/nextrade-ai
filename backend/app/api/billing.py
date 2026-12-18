"""Abonnement : côté membre, côté Stripe et côté administration."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .. import abonnement as ab
from ..app_settings import Plans, save
from ..config import get_settings
from ..db import get_db, utcnow
from ..models import PlanGift, User
from ..security import audit, current_user, owner_only
from ..tenant import OWNER_ID, acting

router = APIRouter(prefix="/api", tags=["abonnement"])
Plan = Literal["essentiel", "pro", "elite"]


@router.get("/billing")
def mine(s: Session = Depends(get_db), u: User = Depends(current_user)):
    return {"status": ab.status(s, u), "plans": ab.plans(s).model_dump()}


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: Plan
    waiver: bool = False  # exécution immédiate demandée, renonciation au droit de rétractation


@router.post("/billing/checkout")
def checkout(body: Choice, s: Session = Depends(get_db), u: User = Depends(current_user)):
    if u.role == "owner":
        raise HTTPException(409, "Le propriétaire a déjà tout, gratuitement")
    if u.stripe_sub and u.plan == body.plan and ab.active(u):
        raise HTTPException(409, "C'est déjà votre formule")
    if not body.waiver:
        raise HTTPException(422, "Cochez la case : l'accès commence tout de suite, ce qui met fin au droit de rétractation")
    audit(s, u.email, "abonnement.renonciation_retractation", {"formule": body.plan})
    return {"url": ab.checkout(s, u, body.plan, get_settings().site_url)}


@router.post("/billing/portal")
def portal(u: User = Depends(current_user)):
    return {"url": ab.portal(u, get_settings().site_url)}


@router.post("/billing/webhook", include_in_schema=False)
async def webhook(request: Request, s: Session = Depends(get_db)):
    if not ab.stripe_ready():
        raise HTTPException(503, "Paiement non configuré")
    payload = await request.body()
    ab.verify(payload, request.headers.get("stripe-signature", ""))
    ab.handle(s, json.loads(payload))
    return {"ok": True}


# --- Administration ------------------------------------------------------------------------
@router.get("/admin")
def admin(s: Session = Depends(get_db), u: User = Depends(owner_only)):
    p = ab.plans(s)
    users = list(s.scalars(select(User).order_by(User.id)))
    rows = [{"id": m.id, "email": m.email, "name": m.name, "owner": m.role == "owner", "plan": m.plan, "until": m.plan_until.isoformat() if m.plan_until else None,
             "source": m.plan_source, "active": ab.active(m), "created_at": m.created_at.isoformat(), "last_login_at": m.last_login_at.isoformat() if m.last_login_at else None} for m in users]
    paying = [m for m in users if m.role != "owner" and ab.active(m) and m.plan_source == "stripe"]
    return {"plans": p.model_dump(), "payments": ab.stripe_ready(), "webhook": get_settings().site_url + "/api/billing/webhook", "env": ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"], "members": rows,
            "gifts": [{"email": g.email, "plan": g.plan, "months": g.months, "note": g.note} for g in s.scalars(select(PlanGift).order_by(PlanGift.created_at))],
            "stats": {"members": len(users) - 1, "paying": len(paying), "trial": sum(1 for m in users if ab.active(m) and m.plan_source == "essai"),
                      "gift": sum(1 for m in users if ab.active(m) and m.plan_source == "cadeau"), "monthly_eur": round(sum(getattr(p, m.plan).price_eur for m in paying), 2)}}


@router.put("/admin/plans")
def set_plans(body: Plans, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    with acting(OWNER_ID):
        save(s, "plans", body)
    audit(s, u.email, "abonnement.formules", body.model_dump())
    return body


class Gift(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    plan: Plan
    months: int = Field(ge=1, le=120)
    note: str = Field("", max_length=120)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return v.strip().lower()


@router.post("/admin/gifts")
def give(body: Gift, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    m = s.scalar(select(User).where(func.lower(User.email) == body.email))
    if m and m.role == "owner":
        raise HTTPException(409, "Le propriétaire a déjà tout, gratuitement")
    if m:
        ab.gift(m, body.plan, body.months)
        done = f"{body.months} mois offerts à {m.email}, jusqu'au {m.plan_until:%d/%m/%Y}"
    else:
        g = s.get(PlanGift, body.email)
        if g:
            g.plan, g.months, g.note = body.plan, g.months + body.months, body.note or g.note
        else:
            s.add(PlanGift(email=body.email, plan=body.plan, months=body.months, note=body.note))
        done = f"{body.months} mois mis de côté pour {body.email} : ils s'appliqueront à son inscription"
    audit(s, u.email, "abonnement.cadeau", body.model_dump())
    return {"message": done}


@router.delete("/admin/gifts/{email}")
def ungive(email: str, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    s.execute(delete(PlanGift).where(PlanGift.email == email.lower()))
    audit(s, u.email, "abonnement.cadeau_retire", {"email": email})
    return {"ok": True}


@router.post("/admin/members/{uid}/revoke")
def revoke(uid: int, s: Session = Depends(get_db), u: User = Depends(owner_only)):
    m = s.get(User, uid)
    if m is None or m.role == "owner":
        raise HTTPException(404, "Compte introuvable")
    ab.revoke(m)
    audit(s, u.email, "abonnement.retrait", {"email": m.email})
    return {"ok": True, "at": utcnow().isoformat()}
