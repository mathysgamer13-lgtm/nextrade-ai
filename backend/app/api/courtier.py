"""Compte chez un courtier. Le compte démo (argent fictif) est ouvert à tous les abonnés ; l'argent réel reste réservé au propriétaire."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..brain.memory import remember
from ..courtier import desk
from ..courtier.t212 import CourtierError
from ..data.service import get_market_data
from ..db import get_db, session_scope, utcnow
from ..models import BrokerAccount, BrokerOrder, User
from ..security import audit, current_user

router = APIRouter(prefix="/api/broker", tags=["courtier"], dependencies=[Depends(current_user)])


def guard(mode: str, u: User) -> None:
    if mode == "live" and u.role != "owner":
        raise HTTPException(403, "L'argent réel est réservé au propriétaire du site. Vous pouvez utiliser le compte démo, avec de l'argent fictif.")
Mode = Literal["demo", "live"]
iso = lambda d: d.isoformat() if d else None  # noqa: E731
RISK_PHRASE = "JE PEUX TOUT PERDRE"


def order_view(o: BrokerOrder) -> dict:
    return {c: getattr(o, c) for c in ("id", "mode", "symbol", "ticker", "name", "side", "quantity", "amount_eur", "origin", "status", "reason", "error", "fill_qty", "fill_value")} | {
        "created_at": iso(o.created_at), "expires_at": iso(o.expires_at), "closed_at": iso(o.closed_at)}


@router.get("")
def overview(s: Session = Depends(get_db), u: User = Depends(current_user)):
    accs = [{"mode": a.mode, "currency": a.currency, "cap_eur": a.cap_eur, "autopilot": a.autopilot, "paused": a.paused, "pause_reason": a.pause_reason, "synced_at": iso(a.synced_at), "error": a.error,
             "created_at": iso(a.created_at), "snapshot": a.snapshot, "engaged": desk.engaged(s, a.mode, a.snapshot)} for a in s.scalars(select(BrokerAccount))]
    owner = u.role == "owner"
    return {"owner": owner, "accounts": [a for a in accs if owner or a["mode"] == "demo"], "gates": desk.gates(s) if owner else None, "orders": [order_view(o) for o in s.scalars(select(BrokerOrder).order_by(BrokerOrder.id.desc()).limit(60))], "phrase": RISK_PHRASE}


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=8, max_length=300)
    secret: str = Field(min_length=8, max_length=300)
    cap_eur: float = Field(1000, ge=10, le=100_000, allow_inf_nan=False)
    adult: bool = False
    phrase: str = Field("", max_length=60)


def _try(fn):
    try:
        return fn()
    except CourtierError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/{mode}/link")
def link(mode: Mode, body: Link, u: User = Depends(current_user)):
    guard(mode, u)
    ok = body.adult and body.phrase.strip().upper() == RISK_PHRASE
    _try(lambda: desk.link(mode, body.key.strip(), body.secret.strip(), ok, body.cap_eur))
    with session_scope() as s:
        audit(s, u.email, f"courtier.liaison_{mode}", {"plafond": body.cap_eur})
    return {"ok": True}


@router.delete("/{mode}/link")
def unlink(mode: Mode, s: Session = Depends(get_db), u: User = Depends(current_user)):
    guard(mode, u)
    s.execute(delete(BrokerAccount).where(BrokerAccount.mode == mode))
    s.execute(update(BrokerOrder).where(BrokerOrder.mode == mode, BrokerOrder.status == "proposed").values(status="cancelled", closed_at=utcnow()))
    audit(s, u.email, f"courtier.retrait_{mode}")
    return {"ok": True}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cap_eur: float | None = Field(None, ge=10, le=100_000, allow_inf_nan=False)
    autopilot: bool | None = None
    paused: bool | None = None


@router.put("/{mode}")
def options(mode: Mode, body: Options, s: Session = Depends(get_db), u: User = Depends(current_user)):
    guard(mode, u)
    a = desk.account(s, mode)
    if a is None:
        raise HTTPException(404, "Aucun compte relié")
    if body.autopilot and mode == "live" and not desk.gates(s)["auto_ok"]:
        raise HTTPException(409, "L'IA n'a pas encore fait ses preuves : chaque achat réel reste à confirmer")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(a, k, v)
    if body.paused is not None:
        a.pause_reason = "Arrêt demandé" if body.paused else ""
        if not body.paused:
            a.day_start = float((a.snapshot or {}).get("total", 0))  # la perte du jour repart d'ici
    audit(s, u.email, f"courtier.reglage_{mode}", body.model_dump(exclude_none=True))
    remember(s, "params", f"Réglages du courtier ({desk.MODES[mode]})", ", ".join(body.model_dump(exclude_none=True)))
    return {"ok": True}


@router.post("/stop")
def stop(s: Session = Depends(get_db), u: User = Depends(current_user)):
    audit(s, u.email, "courtier.arret_urgence")
    s.commit()
    return {"stopped": desk.stop_all()}


@router.post("/{mode}/sync")
def sync(mode: Mode, u: User = Depends(current_user)):
    guard(mode, u)
    _try(lambda: desk.sync(mode))
    return {"ok": True}


class OrderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(min_length=1, max_length=32)
    side: Literal["buy", "sell"]
    amount_eur: float | None = Field(None, gt=0, le=100_000, allow_inf_nan=False)
    fraction: float = Field(1.0, gt=0, le=1, allow_inf_nan=False)
    order_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")


@router.post("/{mode}/orders")
def propose(mode: Mode, body: OrderIn, u: User = Depends(current_user)):
    guard(mode, u)
    """Prépare l'ordre et rend ses contrôles. Rien ne part avant la confirmation."""
    if body.side == "buy" and body.amount_eur is None:
        raise HTTPException(422, "Montant obligatoire")
    r = _try(lambda: desk.propose(get_market_data(), mode, body.symbol, body.side, f"moi:{body.order_id}", amount=body.amount_eur, fraction=body.fraction, reason="Ordre demandé depuis l'application"))
    with session_scope() as s:
        return {"order": order_view(s.get(BrokerOrder, r["id"])), "checks": r["checks"], "ok": r["ok"]}


@router.post("/orders/{oid}/confirm")
def confirm(oid: int, u: User = Depends(current_user)):
    with session_scope() as s:
        if o := s.get(BrokerOrder, oid):
            guard(o.mode, u)
    o = _try(lambda: desk.send(oid))
    with session_scope() as s:
        audit(s, u.email, f"courtier.ordre_{o.mode}", {"symbol": o.symbol, "side": o.side, "montant": o.amount_eur, "statut": o.status})
    return order_view(o)


@router.post("/orders/{oid}/cancel")
def cancel(oid: int, s: Session = Depends(get_db)):
    n = s.execute(update(BrokerOrder).where(BrokerOrder.id == oid, BrokerOrder.status == "proposed").values(status="cancelled", closed_at=utcnow())).rowcount
    if not n:
        raise HTTPException(409, "Cet ordre n'est plus en attente")
    return {"ok": True}


@router.get("/lookup")
def available(symbol: str = Query(max_length=32), mode: Mode = "demo", s: Session = Depends(get_db)):
    a = desk.account(s, mode)
    if a is None:
        raise HTTPException(404, "Aucun compte relié")
    return {"available": _try(lambda: desk.lookup(desk.client(a), symbol)) is not None}
