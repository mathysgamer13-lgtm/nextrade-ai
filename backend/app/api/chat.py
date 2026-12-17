"""Discussion avec l'IA."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..abonnement import check_messages
from ..brain.dialogue import Dialogue, restore, summary
from ..brain.memory import remember
from ..data.service import get_market_data
from ..db import get_db, session_scope
from ..models import ChatMessage, User
from ..security import audit, current_user
from ..trading.broker import Broker, Order, OrderError
from ..trading.risk import eur

router = APIRouter(prefix="/api/chat", tags=["discussion"], dependencies=[Depends(current_user)])


def view(m: ChatMessage) -> dict:
    d = m.data or {}
    return {"id": m.id, "at": m.at.isoformat(), "role": m.role, "text": m.text, "cards": d.get("cards", []), "can_undo": bool(d.get("undo")), "undone": bool(d.get("undone"))}


@router.get("")
def history(s: Session = Depends(get_db)):
    rows = list(s.scalars(select(ChatMessage).order_by(ChatMessage.id.desc()).limit(60)))
    return {"messages": [view(m) for m in reversed(rows)], "mandate": summary(s)}


class Say(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=500)


@router.post("")
def say(body: Say, u: User = Depends(current_user)):
    with session_scope() as s:
        check_messages(s, u)
    t = Dialogue(get_market_data()).answer(body.text)
    with session_scope() as s:
        mine = ChatMessage(role="moi", text=body.text.strip())
        s.add(mine)
        s.flush()
        ia = ChatMessage(role="ia", text="\n".join(t.said), data={"cards": t.cards, "undo": t.undo})
        s.add(ia)
        s.flush()
        if t.undo:
            audit(s, u.email, "ia.consigne", {"texte": body.text[:200]})
            remember(s, "params", "Nouvelle consigne", body.text.strip()[:300])
        return {"messages": [view(mine), view(ia)], "mandate": summary(s)}


@router.post("/{mid}/undo")
def undo(mid: int):
    with session_scope() as s:
        m = s.get(ChatMessage, mid)
        if m is None or not m.data.get("undo") or m.data.get("undone"):
            raise HTTPException(409, "Rien à annuler")
        old = m.data["undo"]
        m.data = m.data | {"undone": True}
    restore(old)
    with session_scope() as s:
        remember(s, "params", "Consigne annulée", "Les réglages précédents sont rétablis.")
        return {"message": view(s.get(ChatMessage, mid)), "mandate": summary(s)}


@router.post("/{mid}/cards/{i}/confirm")
def confirm(mid: int, i: int, u: User = Depends(current_user)):
    """Passe l'ordre virtuel préparé. L'identifiant unique empêche de l'exécuter deux fois."""
    with session_scope() as s:
        m = s.get(ChatMessage, mid)
        if m is None or not 0 <= i < len(m.data.get("cards", [])):
            raise HTTPException(404, "Ordre introuvable")
        c = dict(m.data["cards"][i])
        if c.get("done"):
            raise HTTPException(409, "Cet ordre a déjà été traité")
    md = get_market_data()
    stop = None
    try:
        if c["side"] == "buy":
            # Stop par défaut : 2,5 fois la volatilité habituelle, comme sur l'écran d'achat.
            p = Broker(md).preview(Order(c["symbol"], "buy", f"apercu:{mid}:{i}", "manual", amount_eur=c["amount_eur"]))
            stop = p["price"] - 2.5 * p["atr"] if p["atr"] and p["price"] > 2.5 * p["atr"] else None
        t = Broker(md).execute(Order(c["symbol"], c["side"], f"chat:{mid}:{i}", "manual", amount_eur=c.get("amount_eur"), fraction=c.get("fraction", 1.0), stop_loss=stop, reason="Ordre demandé en parlant à l'IA"))
        c |= {"done": True, "result": f"{'Acheté' if t.side == 'buy' else 'Vendu'} pour {eur(t.notional_eur)}" + (f", résultat {eur(t.realized_pnl_eur)}" if t.realized_pnl_eur is not None else "") + (", avec un stop" if stop else "")}
    except OrderError as e:
        c |= {"done": True, "failed": True, "result": str(e)}
    with session_scope() as s:
        m = s.get(ChatMessage, mid)
        m.data["cards"][i] = c
        flag_modified(m, "data")
        if not c.get("failed"):
            audit(s, u.email, f"ordre.{c['side']}", {"symbol": c["symbol"], "par": "discussion"})
        return {"message": view(m)}


@router.delete("")
def clear(s: Session = Depends(get_db)):
    """Efface la conversation. Les consignes en cours restent actives."""
    s.execute(delete(ChatMessage))
    return {"ok": True}
