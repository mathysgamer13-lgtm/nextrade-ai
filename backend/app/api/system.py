from __future__ import annotations

import threading
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from ..app_settings import SECTIONS, load, save
from ..brain.memory import remember
from ..config import get_settings
from ..data.base import DataError
from ..data.service import analysis_interval, get_market_data
from ..db import get_db, get_engine, session_scope, utcnow
from ..engine.cycle import run_cycle
from ..engine.loop import hub
from ..models import Asset, AuditLog, EngineRun, Notification, Position, ProviderStatus, PushSubscription, ScheduledJob, User
from ..notify import notify, push_configured, send_push, valid_endpoint
from ..security import audit, current_user, require_engine_token
from ..tenant import EVERYONE, acting
from ..trading.broker import engine_state
from ..trading.risk import correlation
from ..trading.valuation import get_portfolio, valuate

public = APIRouter(prefix="/api", tags=["système"])
router = APIRouter(prefix="/api", tags=["système"], dependencies=[Depends(current_user)])
iso = lambda d: d.isoformat() if d else None  # noqa: E731


def engine_clock(s: Session) -> dict:
    """Marche du moteur, commune à tous : ne contient rien de personnel."""
    st = engine_state(s)
    now, c = utcnow(), get_settings()
    age = (now - st.last_cycle_at).total_seconds() if st.last_cycle_at else None
    running = bool(st.lease_until and st.lease_until > now)
    state = "never" if age is None and not running else "running" if running else "ok" if age <= c.engine_stale_seconds else "stopped"
    hour = sum(((r or {}).get("scan") or {}).get("analysed", 0) for r in s.scalars(select(EngineRun.stats).where(EngineRun.started_at > now - timedelta(hours=1))))
    return {"state": state, "last_cycle_at": iso(st.last_cycle_at), "age_seconds": age, "heartbeat_at": iso(st.heartbeat_at), "interval_seconds": c.engine_interval_seconds,
            "data_suspended": st.data_suspended, "data_reason": st.data_reason, "analysed_hour": hour}


def engine_view(s: Session) -> dict:
    pf = get_portfolio(s)
    return engine_clock(s) | {"ai_enabled": pf.ai_enabled, "halted": pf.halted, "halt_reason": pf.halt_reason, "halted_at": iso(pf.halted_at)}


@public.head("/live", include_in_schema=False)
@public.get("/live", include_in_schema=False)
def live():
    """Le processus répond. Ne dépend pas de la base : une coupure de celle-ci ne doit pas provoquer de redémarrages en boucle."""
    return {"ok": True}


@public.head("/health", include_in_schema=False)
@public.get("/health")
def health():
    """Contrôle de disponibilité public : ne révèle aucune donnée personnelle."""
    try:
        with session_scope() as s:
            s.execute(text("SELECT 1"))
            e = engine_clock(s)
    except Exception:
        raise HTTPException(503, "Base de données injoignable") from None
    return {"ok": True, "engine": e["state"], "engine_age_seconds": e["age_seconds"]}


@public.post("/engine/tick", dependencies=[Depends(require_engine_token)], status_code=202)
def tick():
    """Réveil externe. Répond aussitôt ; le cycle tourne en arrière-plan et le bail évite les doublons."""
    with session_scope() as s:
        e = engine_clock(s)
    if e["state"] == "running" or (e["age_seconds"] or 1e9) < get_settings().engine_interval_seconds * 0.8:
        return {"status": "recent", "age_seconds": e["age_seconds"]}
    threading.Thread(target=run_cycle, args=("external",), daemon=True).start()
    return {"status": "started", "age_seconds": e["age_seconds"]}


@router.get("/engine")
def engine(s: Session = Depends(get_db)):
    return engine_view(s)


class Toggle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.post("/engine/ai")
def ai(body: Toggle, s: Session = Depends(get_db), u: User = Depends(current_user)):
    st = get_portfolio(s)
    if st.ai_enabled != body.enabled:
        st.ai_enabled = body.enabled
        audit(s, u.email, "ia.activation" if body.enabled else "ia.suspension")
        remember(s, "params", "IA activée" if body.enabled else "IA suspendue", "Décision prise depuis l'application. Les stops et objectifs restent surveillés.")
    s.flush()
    return engine_view(s)


@router.post("/engine/rearm")
def rearm(s: Session = Depends(get_db), u: User = Depends(current_user)):
    pf = get_portfolio(s)
    if not pf.halted:
        raise HTTPException(409, "Le coupe-circuit n'est pas déclenché")
    pf.halted, pf.halt_reason, pf.halted_at = False, "", None
    pf.peak_equity = valuate(s).equity  # sinon la même perte le déclencherait de nouveau au cycle suivant
    audit(s, u.email, "coupe_circuit.rearmement")
    remember(s, "params", "Coupe-circuit réarmé", "La perte maximale est désormais mesurée depuis la valeur actuelle.")
    s.flush()
    return engine_view(s)


@router.post("/engine/run", status_code=202)
def run_now(s: Session = Depends(get_db), u: User = Depends(current_user)):
    if engine_view(s)["state"] == "running":
        return {"status": "busy"}
    audit(s, u.email, "moteur.cycle_manuel")
    threading.Thread(target=run_cycle, args=("manual",), daemon=True).start()
    return {"status": "started"}


# --- Risque et réglages ----------------------------------------------------------
@router.get("/risk")
def risk():
    with session_scope() as s:
        l, v, pf, st = load(s, "risk"), valuate(s), get_portfolio(s), engine_view(s)
        held = [(p.symbol, p.market, a.provider, a.name) for p, a in s.execute(select(Position, Asset).join(Asset, Asset.symbol == Position.symbol))]
        loss_at_stop = 0.0
        unprotected = []
        for i in v.items:
            p = i["position"]
            if p.stop_loss:
                loss_at_stop += max(0.0, p.qty * (i["price"] - p.stop_loss) * i["fx"])
            else:
                unprotected.append(p.symbol)
        markets: dict[str, float] = {}
        for i in v.items:
            markets[i["position"].market] = markets.get(i["position"].market, 0) + i["value"]
        eq = v.equity or 1
        usage = {"exposure": v.exposure / eq, "positions": len(v.items), "largest": max((i["value"] / eq for i in v.items), default=0), "day_return": v.day_return,
                 "drawdown": v.drawdown, "loss_at_stop": loss_at_stop / eq, "unprotected": unprotected, "markets": {k: x / eq for k, x in markets.items()}}
        limits = l.model_dump()
    md, frames, missing = get_market_data(), {}, []
    for sym, market, provider, _ in held[:12]:
        try:
            frames[sym], _p = md.get_candles(sym, analysis_interval(market), provider, 520)
        except DataError:
            missing.append(sym)
    syms = list(frames)
    matrix = [[1.0 if a == b else (round(c, 2) if (c := correlation(frames[a], frames[b])) is not None else None) for b in syms] for a in syms]
    return {"limits": limits, "usage": usage, "engine": st, "correlation": {"symbols": syms, "matrix": matrix, "missing": missing}}


@router.get("/settings")
def settings(s: Session = Depends(get_db)):
    return {k: load(s, k).model_dump() for k in SECTIONS if k not in ("access", "mandate")}


@router.put("/settings/{section}")
def update_settings(section: Literal["risk", "fees", "auto", "notify"], body: dict, s: Session = Depends(get_db), u: User = Depends(current_user)):
    old = load(s, section)
    try:
        new = SECTIONS[section].model_validate(body)
    except ValidationError as e:
        raise HTTPException(422, "; ".join(f"{'.'.join(map(str, x['loc']))} : {x['msg']}" for x in e.errors())[:400]) from None
    if section == "auto" and (not new.markets or set(new.markets) - {"crypto", "stock", "etf", "forex", "commodity"}):
        raise HTTPException(422, "Choisissez au moins un marché valide")
    save(s, section, new)
    a, b = old.model_dump(), new.model_dump()
    diff = {k: {"avant": a[k], "apres": b[k]} for k in b if a[k] != b[k]}
    if diff:
        audit(s, u.email, f"reglages.{section}", diff)
        if section != "notify":
            remember(s, "params", f"Réglages modifiés : {section}", ", ".join(diff), data=diff)
    return b


# --- Notifications ------------------------------------------------------------------
@router.get("/notifications")
def notifications(limit: int = Query(50, ge=1, le=200), s: Session = Depends(get_db)):
    rows = s.scalars(select(Notification).order_by(Notification.id.desc()).limit(limit))
    return {"unread": s.scalar(select(func.count()).select_from(Notification).where(~Notification.read)),
            "items": [{"id": n.id, "at": iso(n.at), "kind": n.kind, "title": n.title, "body": n.body, "url": n.url, "read": n.read, "push_status": n.push_status} for n in rows]}


@router.post("/notifications/read")
def read_all(s: Session = Depends(get_db)):
    s.execute(update(Notification).where(~Notification.read).values(read=True))
    return {"ok": True}


class Keys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class Subscription(BaseModel):
    endpoint: str = Field(max_length=600)
    keys: Keys


@router.get("/push")
def push_state(s: Session = Depends(get_db)):
    return {"configured": push_configured(), "public_key": get_settings().vapid_public_key, "devices": s.scalar(select(func.count()).select_from(PushSubscription))}


@router.post("/push/subscribe")
def subscribe(body: Subscription, s: Session = Depends(get_db), u: User = Depends(current_user)):
    if not valid_endpoint(body.endpoint):
        raise HTTPException(422, "Service de notification non reconnu")
    with acting(EVERYONE):
        # Un appareil ne reçoit que les alertes du dernier compte qui s'y est abonné.
        s.execute(delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint, PushSubscription.user_id != u.id))
    row = s.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if row:
        row.p256dh, row.auth, row.failures = body.keys.p256dh, body.keys.auth, 0
    else:
        if (s.scalar(select(func.count()).select_from(PushSubscription)) or 0) >= 10:
            raise HTTPException(409, "Dix appareils au maximum")
        s.add(PushSubscription(endpoint=body.endpoint, p256dh=body.keys.p256dh, auth=body.keys.auth))
    audit(s, u.email, "push.abonnement")
    return {"ok": True}


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=600)


@router.post("/push/unsubscribe")
def unsubscribe(body: Endpoint, s: Session = Depends(get_db)):
    s.execute(delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    return {"ok": True}


@router.post("/push/test")
def push_test():
    with session_scope() as s:
        n = Notification(kind="engine", title="Notification de test", body="Les alertes NEXTRADE AI arrivent bien sur cet appareil.", url="/parametres")
        s.add(n)
        s.flush()
        nid = n.id
    return send_push(nid)


# --- Statut ------------------------------------------------------------------------------
@router.get("/status")
def status(s: Session = Depends(get_db), u: User = Depends(current_user)):
    owner = u.role == "owner"
    c, now = get_settings(), utcnow()
    runs = list(s.scalars(select(EngineRun).order_by(EngineRun.id.desc()).limit(30)))
    since = now - timedelta(hours=24)
    # Disponibilité mesurée : part des tranches de 20 minutes contenant au moins un cycle terminé.
    first = s.scalar(select(func.min(EngineRun.started_at)))
    done = list(s.scalars(select(EngineRun.finished_at).where(EngineRun.finished_at > since, EngineRun.status.in_(("ok", "error")))))
    begin = max(since, first) if first else None
    slots = max(1, int((now - begin).total_seconds() // 1200)) if begin else 0
    hit = len({int((d - begin).total_seconds() // 1200) for d in done if d >= begin}) if begin else 0
    size = None
    if get_engine().dialect.name == "postgresql":
        size = s.execute(text("SELECT pg_database_size(current_database())")).scalar()
    elif get_engine().dialect.name == "sqlite":
        size = s.execute(text("SELECT page_count * page_size FROM pragma_page_count(), pragma_page_size()")).scalar()
    return {
        "engine": engine_view(s), "uptime_24h": min(1.0, hit / slots) if slots else None, "measured_since": iso(begin),
        "runs": [{"id": r.id, "started_at": iso(r.started_at), "finished_at": iso(r.finished_at), "runner": r.runner.split(":")[0], "trigger": r.trigger, "status": r.status,
                  "gap_seconds": r.gap_seconds, "stats": r.stats if owner else {}, "error": r.error[:600] if owner else ""} for r in runs],
        "providers": [{"provider": p.provider, "ok": p.ok, "last_ok_at": iso(p.last_ok_at), "last_error_at": iso(p.last_error_at), "last_error": p.last_error,
                       "cooldown_until": iso(p.cooldown_until) if p.cooldown_until and p.cooldown_until > now else None} for p in s.scalars(select(ProviderStatus))],
        "jobs": [{"name": j.name, "last_run_at": iso(j.last_run_at), "status": j.last_status} for j in s.scalars(select(ScheduledJob)) if j.name != "universe_cursor"],
        "stream": hub.stream_status, "database": {"kind": get_engine().dialect.name, "bytes": size},
        "push_configured": push_configured(), "owner": owner, "environment": c.environment, "server_time": now.isoformat(),
    }


@router.get("/audit")
def audit_log(limit: int = Query(50, ge=1, le=200), s: Session = Depends(get_db), u: User = Depends(current_user)):
    """Chacun voit ses propres actions. Le propriétaire voit en plus les connexions et les accès, jamais les ordres des autres."""
    mine = AuditLog.actor == u.email
    if u.role == "owner":
        mine = or_(mine, AuditLog.action.startswith("connexion."), AuditLog.action.startswith("membre."), AuditLog.action.startswith("compte."))
    return [{"id": a.id, "at": iso(a.at), "actor": a.actor, "action": a.action, "detail": a.detail, "ip": a.ip} for a in s.scalars(
        select(AuditLog).where(mine).order_by(AuditLog.id.desc()).limit(limit))]
