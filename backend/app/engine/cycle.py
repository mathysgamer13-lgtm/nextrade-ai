"""Un cycle complet du moteur. Chaque étape est rejouable : une coupure à n'importe quel moment est sans conséquence."""
from __future__ import annotations

import logging
import time
import traceback
from datetime import timedelta
from typing import Callable

import pandas as pd
from sqlalchemy import delete, func, or_, select

from ..app_settings import load
from ..brain.market import Context, Result, asset_result, latest_analyses, load_context, store
from ..brain.memory import remember
from ..config import get_settings
from ..data.base import INTERVAL_SECONDS, DataError, NotFound
from ..data.service import MarketData, analysis_interval, get_market_data, group_of
from ..data.yahoo import UNCLEAR
from ..data.universe import discover, seed
from ..db import session_scope, utcnow
from ..models import (Analysis, Asset, AuditLog, Backtest, CandleCache, Decision, EngineRun, EquitySnapshot, Favorite, MemoryEvent, Notification, Position,
                      Prediction, ScheduledJob)
from ..notify import notify
from ..trading.autotrader import remembered, run_entries, run_exits
from ..trading.broker import Broker, engine_state
from ..trading.risk import pct
from ..trading.valuation import get_portfolio, valuate
from . import lease

log = logging.getLogger("nextrade.engine")


def due(name: str, every: timedelta) -> bool:
    with session_scope() as s:
        j = s.get(ScheduledJob, name)
        return j is None or j.last_run_at is None or utcnow() - j.last_run_at >= every


def done(name: str, status: str = "ok") -> None:
    with session_scope() as s:
        j = s.get(ScheduledJob, name) or ScheduledJob(name=name)
        j.last_run_at, j.last_status = utcnow(), status[:300]
        s.add(j)


def run_cycle(trigger: str = "schedule", md: MarketData | None = None, owner: str | None = None, time_budget: float = 200) -> dict:
    """Exécute un cycle si personne d'autre ne le fait déjà."""
    owner = owner or lease.OWNER
    if not lease.acquire(owner):
        return {"status": "busy"}
    md = md or get_market_data()
    now = utcnow()
    interrupted = lease.mark_interrupted()
    with session_scope() as s:
        st = engine_state(s)
        gap = (now - st.last_cycle_at).total_seconds() if st.last_cycle_at else None
        run = EngineRun(runner=owner[:80], trigger=trigger, status="running", gap_seconds=gap)
        s.add(run)
        s.flush()
        rid = run.id
    stats: dict = {}
    if interrupted or (gap and gap > get_settings().engine_stale_seconds):
        _report_gap(gap, interrupted, trigger)
    lease.renew(owner)
    deadline = time.monotonic() + time_budget
    status, error = "ok", ""
    steps: list[tuple[str, Callable]] = [
        ("universe", lambda: _universe(md)), ("positions", lambda: Broker(md).refresh_positions()), ("predictions", lambda: _resolve(md)),
        ("scan", lambda: _scan_and_trade(md, owner, deadline)), ("snapshot", _snapshot), ("maintenance", _maintenance)]
    for name, fn in steps:
        try:
            stats[name] = fn()
        except Exception as e:  # une étape en échec ne doit pas empêcher les suivantes, surtout pas les stops
            log.exception("Étape %s", name)
            status = "error"
            error += f"[{name}] {type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}\n"
            stats[name] = {"error": str(e)[:200]}
        if not lease.renew(owner):
            status, error = "interrupted", error + "Bail perdu au profit d'un autre exécutant"
            break
    with session_scope() as s:
        r = s.get(EngineRun, rid)
        r.finished_at, r.status, r.stats, r.error = utcnow(), status, stats, error[:4000]
        if status != "interrupted":
            engine_state(s).last_cycle_at = utcnow()
        if status == "error":
            remember(s, "error", "Erreur pendant un cycle du moteur", error[:1500])
    lease.release(owner)
    return {"status": status, "run": rid, "stats": stats}


def _report_gap(gap: float | None, interrupted: int, trigger: str) -> None:
    mins = (gap or 0) / 60
    text = f"Aucun cycle pendant {mins:.0f} minutes." if gap else "Le premier cycle avait été coupé."
    if interrupted:
        text += f" {interrupted} cycle interrompu brutalement."
    text += " Les stops et objectifs sont rejoués sur toute la période manquée."
    with session_scope() as s:
        remember(s, "incident", "Moteur relancé après une interruption", text, data={"gap_seconds": gap, "trigger": trigger})
    if gap and gap > get_settings().engine_stale_seconds:
        notify("engine", "Moteur relancé", text, "/serveur", dedupe_minutes=180)


def _universe(md: MarketData) -> dict:
    with session_scope() as s:
        n = s.scalar(select(func.count()).select_from(Asset)) or 0
    out = {}
    if n < 50:
        out["seeded"] = seed(md)
    if due("universe", timedelta(hours=1)):
        # Quelques listes par heure : l'univers complet est parcouru en une dizaine d'heures sans brusquer Yahoo.
        r = discover(md, yahoo_steps=3)
        done("universe", f"{r['new']} nouveaux actifs" + (f" ; {len(r['errors'])} erreur(s)" if r["errors"] else ""))
        out |= r
    return out


def _resolve(md: MarketData) -> dict:
    """Compare les prédictions arrivées à échéance au résultat réel."""
    with session_scope() as s:
        pend = [(p.id, p.symbol, p.interval, p.bar_ts, p.horizon, a.provider) for p, a in s.execute(
            select(Prediction, Asset).join(Asset, Asset.symbol == Prediction.symbol).where(Prediction.resolved_at.is_(None)).order_by(Prediction.bar_ts).limit(400))]
    ready = [p for p in pend if utcnow() >= p[3] + timedelta(seconds=INTERVAL_SECONDS[p[2]] * (p[4] + 1))]
    n, by = 0, {}
    for p in ready:
        by.setdefault((p[1], p[2], p[5]), []).append(p)
    for (sym, interval, provider), items in list(by.items())[:15]:
        try:
            df, _ = md.get_candles(sym, interval, provider, 520)
        except DataError:
            continue
        with session_scope() as s:
            for pid, _s, _i, bar, horizon, _p in items:
                i = df.index.searchsorted(pd.Timestamp(bar))
                row = s.get(Prediction, pid)
                if i >= len(df) or df.index[i] != pd.Timestamp(bar):
                    if utcnow() - bar > timedelta(days=60):
                        s.delete(row)  # bougie disparue : résultat invérifiable, donc non compté
                    continue
                if i + horizon >= len(df):
                    continue
                # Même convention que l'entraînement : entrée à l'ouverture suivante, sortie à la clôture de l'horizon.
                ret = float(df["close"].iloc[i + horizon] / df["open"].iloc[i + 1] - 1)
                cost = _round_trip(s, sym)
                row.resolved_at, row.outcome_return, row.outcome_up = utcnow(), ret - cost, ret - cost > 0
                n += 1
                if row.source == "ensemble" and not row.outcome_up and ret < -0.05:
                    remember(s, "error", f"Avis d'achat démenti : {sym}", f"L'actif a varié de {pct(ret)} dans les {horizon} bougies suivantes.", sym)
    return {"resolved": n, "waiting": len(pend) - n}


def _round_trip(s, symbol: str) -> float:
    a = s.get(Asset, symbol)
    fee = load(s, "fees").get(a.market)
    return 2 * (fee.rate + fee.slippage)


def _pick(budget: int) -> list[Asset]:
    """Positions d'abord, puis favoris, puis les actifs analysés il y a le plus longtemps.

    Le tri et les limites sont faits par la base : l'offre gratuite de Supabase plafonne aussi le volume de données lu.
    """
    now = utcnow()
    last = Asset.last_analyzed_at
    with session_scope() as s:
        held, fav = list(s.scalars(select(Position.symbol))), list(s.scalars(select(Favorite.symbol)))
        out = list(s.scalars(select(Asset).where(Asset.symbol.in_(held), or_(last.is_(None), last < now - timedelta(minutes=14)))))
        for provider, quota, wait in (("binance", budget, timedelta(minutes=55)), ("yahoo", budget // 2, timedelta(hours=3))):
            # Quota par fournisseur : Binance, rapide, n'est pas ralenti par Yahoo, et inversement.
            q = select(Asset).where(Asset.active, Asset.failures < 6, Asset.provider == provider, Asset.symbol.not_in(held), or_(last.is_(None), last < now - wait))
            q = q.order_by(Asset.symbol.in_(fav).desc(), last.asc().nulls_first(), Asset.turnover_eur.desc().nulls_last()).limit(quota * 2)
            rows = [a for a in s.scalars(q) if a.last_analyzed_at is None or now - a.last_analyzed_at >= wait * (1 + a.failures)]
            out += rows[:quota]
    crypto = [a for a in out if a.provider != "yahoo"]
    yahoo = [a for a in out if a.provider == "yahoo"]
    room = max(budget - len(yahoo), budget // 2)
    return crypto[:room] + yahoo


def _scan_and_trade(md: MarketData, owner: str, deadline: float) -> dict:
    with session_scope() as s:
        auto = load(s, "auto")
        ctx: dict[str, Context] = {g: load_context(s, g, auto.min_score) for g in ("crypto", "classic")}
        watched = set(s.scalars(select(Favorite.symbol))) | set(s.scalars(select(Position.symbol)))
    picks = _pick(get_settings().scan_budget)
    results: list[Result] = []
    names: dict[str, str] = {}
    fails, tried, skipped, new = [], 0, 0, 0
    for i, a in enumerate(picks):
        if time.monotonic() > deadline:
            break
        if not md.available(a.provider) and not any(md.available(x) for x in md.fallback.get(a.provider, [])):
            skipped += 1
            continue
        if i % 5 == 4:
            lease.renew(owner)
        tried += 1
        ok, fatal = False, False
        try:
            r = asset_result(md, a, ctx[group_of(a.market)])
            ok = True
        except NotFound as e:
            fatal = True
            fails.append(f"{a.symbol} : {e}")
        except DataError as e:
            # Historique court ou bourse fermée longtemps : propre à l'actif, pas au fournisseur.
            fatal = "insuffisant" in str(e) or "trop ancienne" in str(e) or "figés" in str(e)
            fails.append(f"{a.symbol} : {e}")
        with session_scope() as s:
            row = s.get(Asset, a.symbol)
            row.last_analyzed_at = utcnow()
            row.failures = 0 if ok else row.failures + (1 if fatal else 0)
            if ok:
                names[a.symbol] = a.name
                first = store(s, r)
                new += first
                results.append(r)
        if ok and first:
            _alerts(r, a, watched)
    if any(r.market != "crypto" for r in results):
        # Yahoo a répondu pour d'autres actifs : ceux-ci sont donc bien inconnus, et non victimes d'une panne.
        unknown = [f.split(" : ")[0] for f in fails if UNCLEAR in f]
        with session_scope() as s:
            for a in s.scalars(select(Asset).where(Asset.symbol.in_(unknown))):
                a.failures += 1
    provider_fails = [f for f in fails if not any(k in f for k in ("insuffisant", "trop ancienne", "figés", "Aucune donnée", "Paire"))]
    _data_guard(tried, len(provider_fails), skipped, len(picks))

    broker = Broker(md)
    sold = run_exits(broker, results)
    bought = run_entries(broker, results + remembered({r.symbol for r in results}))
    return {"analysed": len(results), "new": new, "tried": tried, "skipped": skipped, "failures": fails[:12], "bought": bought, "sold": sold}


def _alerts(r: Result, a: Asset, watched: set[str]) -> None:
    if r.verdict == "buy":
        notify("opportunity", f"Opportunité : {a.name}", f"Score {r.score:.0f}/100 · {r.components[0]['detail']}", f"/actif/{a.symbol}", dedupe_minutes=720)
    if a.symbol in watched and (r.indicators.get("vol_rank") or 0) > 0.95:
        notify("volatility", f"Forte volatilité : {a.name}", "Plus élevée que 95 % des 250 dernières bougies", f"/actif/{a.symbol}", dedupe_minutes=1440)


def _data_guard(tried: int, failed: int, skipped: int, total: int) -> None:
    """Suspend les nouveaux achats lorsque les fournisseurs répondent mal ; reprend seul quand ils se rétablissent."""
    bad = total >= 4 and (failed + skipped) / total > 0.5
    reason = f"{failed + skipped} actifs sur {total} sans données fiables au dernier cycle" if bad else ""
    with session_scope() as s:
        st = engine_state(s)
        if total < 4:
            return
        was = st.data_suspended
        st.data_suspended, st.data_reason = bad, reason
        if bad and not was:
            remember(s, "incident", "Nouveaux achats suspendus : données insuffisantes", reason)
        if was and not bad:
            remember(s, "incident", "Données rétablies, achats de nouveau autorisés")
    if bad and not was:
        notify("connection", "Problème de données", reason + ". Les nouveaux achats sont suspendus.", "/serveur", dedupe_minutes=180)
    elif was and not bad:
        notify("connection", "Données rétablies", "Les achats sont de nouveau autorisés.", "/serveur", dedupe_minutes=180)


def _snapshot() -> dict:
    today = utcnow().date().isoformat()
    tripped = ""
    with session_scope() as s:
        pf, st, limits = get_portfolio(s), engine_state(s), load(s, "risk")
        v = valuate(s)
        if pf.day != today:
            pf.day, pf.day_start_equity = today, v.equity
        pf.peak_equity = max(pf.peak_equity, v.equity)
        v = valuate(s)
        if not st.halted and v.drawdown <= -limits.max_drawdown:
            tripped = f"Perte de {pct(-v.drawdown)} depuis le plus haut (limite {pct(limits.max_drawdown)})"
            st.halted, st.halt_reason, st.halted_at = True, tripped, utcnow()
            remember(s, "incident", "Coupe-circuit déclenché", tripped + ". Aucun nouvel achat avant réarmement manuel.")
        last = s.scalar(select(EquitySnapshot).order_by(EquitySnapshot.id.desc()).limit(1))
        if last is None or utcnow() - last.at >= timedelta(minutes=14) or abs(last.equity - v.equity) > 0.002 * v.equity:
            s.add(EquitySnapshot(equity=v.equity, cash=v.cash, exposure=v.exposure, drawdown=v.drawdown))
    if tripped:
        notify("risk", "Coupe-circuit déclenché", tripped + ". Aucun nouvel achat avant votre accord.", "/risques")
    return {"equity": round(v.equity, 2)}


def _maintenance() -> dict:
    if not due("maintenance", timedelta(hours=24)):
        return {}
    now = utcnow()
    with session_scope() as s:
        # Base gratuite limitée à 500 Mo : les transactions et les versions sont conservées, le reste est borné.
        for model, col, days in ((Analysis, Analysis.created_at, 30), (Decision, Decision.at, 365), (Notification, Notification.at, 60), (EngineRun, EngineRun.started_at, 21),
                                 (AuditLog, AuditLog.at, 180), (MemoryEvent, MemoryEvent.at, 730), (CandleCache, CandleCache.fetched_at, 30), (Backtest, Backtest.created_at, 120)):
            s.execute(delete(model).where(col < now - timedelta(days=days)))
        # Courbe du capital : un point par jour au-delà de 30 jours.
        day = func.date(EquitySnapshot.at)
        keep = select(func.max(EquitySnapshot.id)).group_by(day)
        s.execute(delete(EquitySnapshot).where(EquitySnapshot.at < now - timedelta(days=30), EquitySnapshot.id.not_in(keep)))
        # Actifs disparus des classements : ils ne sont plus analysés, sauf s'ils sont suivis.
        used = or_(Asset.symbol.in_(select(Position.symbol)), Asset.symbol.in_(select(Favorite.symbol)))
        for a in s.scalars(select(Asset).where(Asset.last_seen_at < now - timedelta(days=21), Asset.market.in_(("crypto", "stock", "etf")), ~Asset.source.startswith("Liste"), ~used)):
            a.active = False
        for a in s.scalars(select(Asset).where(Asset.failures >= 6)):
            if a.last_analyzed_at and now - a.last_analyzed_at > timedelta(days=7):
                a.failures = 3  # nouvelle chance hebdomadaire
    from ..brain.learning import review_models
    alerts: list[tuple] = []
    with session_scope() as s:
        review_models(s, lambda *a: alerts.append(a))
    for a in alerts:
        notify(*a)
    done("maintenance")
    return {"done": True}


def opportunities(s, limit: int = 50) -> list[Analysis]:
    rows = latest_analyses(s, light=True)
    active = set(s.scalars(select(Asset.symbol).where(Asset.active, Asset.tradable)))
    return sorted((a for a in rows.values() if a.symbol in active), key=lambda a: (a.verdict != "buy", a.verdict == "avoid", -a.score))[:limit]
