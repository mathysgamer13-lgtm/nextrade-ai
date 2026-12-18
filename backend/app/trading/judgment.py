"""Gestion des positions comme un trader : l'IA juge chacune à chaque passage, au lieu d'attendre un chiffre fixé à l'avance.

- elle sort quand la raison d'acheter a disparu (tendance retournée, score effondré) ;
- elle encaisse la moitié d'un gros gain quand le mouvement s'essouffle, et laisse courir le reste ;
- elle relève son stop à mesure que le gain grandit, pour ne jamais rendre tout un bénéfice ;
- elle libère l'argent d'une position qui ne bouge plus ;
- elle remplace sa position la plus faible quand une occasion nettement meilleure se présente ;
- elle devient défensive quand le marché dans son ensemble chute.

Les seuils sont exprimés en volatilité habituelle de l'actif (ATR), pas en pourcentage fixe : 3 % est énorme pour un ETF et rien pour une petite crypto.
Toutes les ventes passent par le courtier virtuel et ses contrôles, avec un identifiant d'ordre unique.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from ..app_settings import load
from ..brain.market import latest_analyses
from ..data import news
from ..db import session_scope, utcnow
from ..events import emit
from ..models import Asset, Position, Trade
from ..notify import notify
from ..trading.risk import eur, pct
from .broker import Broker, Order, OrderError
from .valuation import get_portfolio, valuate

log = logging.getLogger("nextrade.judgment")
MOOD_REF = {"crypto": "BTCUSDT", "classic": "SPY"}


def young(p: Position) -> bool:
    """Une position vient d'être prise : on la laisse vivre avant de la juger."""
    return utcnow() - p.opened_at < (timedelta(hours=4) if p.market == "crypto" else timedelta(days=1))


def mood(s, group: str) -> tuple[bool, str]:
    """Marché défavorable dans son ensemble : la référence (bitcoin ou S&P 500) est en baisse ou en stress."""
    a = latest_analyses(s, [MOOD_REF[group]], 5, light=True).get(MOOD_REF[group])
    bad = bool(a and a.regime in ("bear", "stress"))
    return bad, ("le bitcoin" if group == "crypto" else "le S&P 500") + (" est en baisse" if a and a.regime == "bear" else " est très agité")


def _snapshot():
    with session_scope() as s:
        items = [i for i in valuate(s).items if i["position"].managed_by == "auto"]
        rows = latest_analyses(s, [i["position"].symbol for i in items], 3)
        names = dict(s.execute(select(Asset.symbol, Asset.name).where(Asset.symbol.in_([i["position"].symbol for i in items]))).all())
        s.expunge_all()
    return items, rows, names


def _sell(broker: Broker, sym: str, oid: str, reason: str, fraction: float = 1.0) -> bool:
    with session_scope() as s:
        if s.scalar(select(Trade.id).where(Trade.client_order_id == oid)):
            return False
    try:
        broker.execute(Order(sym, "sell", oid, "auto", fraction=fraction, reason=reason))
        return True
    except OrderError as e:
        log.info("Vente %s : %s", sym, e)
        return False


def manage(broker: Broker) -> list[str]:
    with session_scope() as s:
        if not get_portfolio(s).ai_enabled or get_portfolio(s).halted:
            return []
        min_score = load(s, "auto").min_score
    items, rows, names = _snapshot()
    out = []
    for i in items:
        p, a = i["position"], rows.get(i["position"].symbol)
        if a is None:
            continue
        atr, ind = float(a.indicators.get("atr") or 0), a.indicators
        if atr <= 0:
            continue
        if p.take_profit is not None:
            # Position prise avant la gestion au jugement : son objectif fixe laisse la place à l'encaissement partiel et au stop suiveur.
            with session_scope() as s:
                if row := s.get(Position, p.id):
                    row.take_profit = None
        name, price = names.get(p.symbol, p.symbol), i["price"]
        gain = (price - p.avg_price) / atr  # en nombre de volatilités habituelles
        age = utcnow() - p.opened_at
        rsi, hist = ind.get("rsi"), ind.get("macd_hist")
        # 1. La raison d'acheter a disparu.
        if not young(p) and a.verdict == "avoid" and a.score < 25 and a.regime in ("bear", "stress"):
            why = f"La situation a changé : tendance {'baissière' if a.regime == 'bear' else 'très agitée'}, score {a.score:.0f}/100. Je sors {'avec un gain' if i['pnl'] > 0 else 'avant que la perte grossisse'} ({pct(i['pnl_pct'])})."
            if _sell(broker, p.symbol, f"auto:judge:{p.id}", why):
                out.append(p.symbol)
            continue
        # 1 bis. Mauvaises nouvelles sur une position déjà en perte : inutile d'attendre le stop.
        with session_scope() as s:
            press = news.mood(s, p.symbol, 24)
        if not young(p) and i["pnl"] < 0 and press["count"] >= 2 and press["score"] <= -0.5:
            if _sell(broker, p.symbol, f"auto:news:{p.id}", f"Mauvaises nouvelles : « {press['top']['title'][:110]} » ({press['top']['source']}). Je sors à {pct(i['pnl_pct'])} plutôt que d'attendre le stop."):
                out.append(p.symbol)
            continue
        # 2. Gros gain et mouvement qui s'essouffle : la moitié est encaissée, le reste continue.
        if gain >= 2.5 and ((rsi is not None and rsi >= 72) or (hist is not None and hist < 0)):
            tired = f"RSI à {rsi:.0f}, très haut" if rsi is not None and rsi >= 72 else "l'élan faiblit"
            if _sell(broker, p.symbol, f"auto:part:{p.id}", f"J'encaisse la moitié : {pct(i['pnl_pct'])}, et {tired}. Le reste continue, protégé par un stop relevé.", 0.5):
                out.append(p.symbol)
        # 3. L'argent dort.
        if age > (timedelta(days=5) if p.market == "crypto" else timedelta(days=15)) and abs(gain) < 0.5 and a.score < min_score:
            if _sell(broker, p.symbol, f"auto:idle:{p.id}", f"Rien ne bouge depuis {age.days} jours ({pct(i['pnl_pct'])}) : je libère l'argent pour une meilleure occasion."):
                out.append(p.symbol)
            continue
        # 4. Stop suiveur : au-delà d'une volatilité de gain, la position ne peut plus finir en perte ; au-delà de deux, le stop suit le cours.
        new = p.stop_loss or 0
        if gain >= 1:
            new = max(new, p.avg_price * 1.004)  # couvre les frais
        if gain >= 2:
            new = max(new, price - 2 * atr)
        if new and new > (p.stop_loss or 0) + 0.25 * atr and new < price:
            with session_scope() as s:
                row = s.get(Position, p.id)
                if row:
                    row.stop_loss = new
            emit("params", f"Stop relevé : {name}", f"{pct(i['pnl_pct'])} de gain : si le cours redescend, je vends au plus bas à {new:.6g}"
                 + (", sans perte." if new < price - 2 * atr + 1e-9 or gain < 2 else ", en gardant une partie du gain."), p.symbol)
    return out


def rotate(broker: Broker, candidate_symbol: str, candidate_name: str, candidate_score: float) -> bool:
    """Portefeuille plein et occasion nettement meilleure : la position la plus faible laisse sa place."""
    items, rows, names = _snapshot()
    weak = []
    for i in items:
        p, a = i["position"], rows.get(i["position"].symbol)
        atr = float((a.indicators if a else {}).get("atr") or 0)
        if a is None or young(p) or atr <= 0 or (i["price"] - p.avg_price) / atr >= 1 or a.score > candidate_score - 20:
            continue
        weak.append((a.score, i))
    if not weak:
        return False
    score, i = min(weak, key=lambda x: x[0])
    p = i["position"]
    return _sell(broker, p.symbol, f"auto:rotate:{p.id}", f"Je remplace {names.get(p.symbol, p.symbol)} ({score:.0f}/100, sans élan, {pct(i['pnl_pct'])}) par {candidate_name}, "
                 f"nettement plus prometteur ({candidate_score:.0f}/100).")


def journal() -> None:
    """Bilan de fin de journée, comme le compte rendu d'un trader."""
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        v = valuate(s)
        trades = list(s.scalars(select(Trade).where(Trade.executed_at >= day, Trade.origin == "auto")))
        buys, sells = [t for t in trades if t.side == "buy"], [t for t in trades if t.side == "sell"]
        won = sum(t.realized_pnl_eur or 0 for t in sells)
        bad = [g for g in ("crypto", "classic") if mood(s, g)[0]]
    txt = f"{len(buys)} achat{'s' if len(buys) > 1 else ''}, {len(sells)} vente{'s' if len(sells) > 1 else ''}" + (f" pour {eur(won)} de résultat" if sells else "")
    txt += f". Capital {eur(v.equity)}, {pct(v.day_return)} aujourd'hui, {len(v.items)} position{'s' if len(v.items) > 1 else ''} ouverte{'s' if len(v.items) > 1 else ''}."
    txt += " Marché défavorable : je reste prudente." if bad else " Je continue de chercher les meilleures occasions."
    notify("strategy", "Bilan du jour", txt, "/direct", dedupe_minutes=600)
