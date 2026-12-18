from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, UTCDateTime, utcnow
from .tenant import Personal, Shared, current_uid

Ts = Mapped[datetime]
TsN = Mapped[datetime | None]


def ts(**kw):
    return mapped_column(UTCDateTime, default=utcnow, **kw)


def ts_null(**kw):
    return mapped_column(UTCDateTime, nullable=True, default=None, **kw)


# --- Comptes -----------------------------------------------------------------
class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("google_sub", name="uq_users_google_sub"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), default="")  # vide : connexion par Google uniquement
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Ts = ts()
    name: Mapped[str] = mapped_column(String(80), default="", server_default="")
    role: Mapped[str] = mapped_column(String(10), default="member", server_default="owner")  # owner | member
    google_sub: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_login_at: TsN = ts_null()
    # Abonnement. Le propriétaire n'en a pas besoin.
    plan: Mapped[str] = mapped_column(String(12), default="", server_default="")  # essentiel | pro | elite
    plan_until: TsN = ts_null()
    plan_source: Mapped[str] = mapped_column(String(10), default="", server_default="")  # essai | stripe | cadeau
    trial_used: Mapped[bool] = mapped_column(default=False, server_default=false())
    stripe_customer: Mapped[str] = mapped_column(String(64), default="", server_default="")
    stripe_sub: Mapped[str] = mapped_column(String(64), default="", server_default="")


class PlanGift(Base):
    """Mois offerts par le propriétaire à une adresse, appliqués dès qu'elle a un compte."""

    __tablename__ = "plan_gifts"
    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    plan: Mapped[str] = mapped_column(String(12))
    months: Mapped[int] = mapped_column(default=1)
    note: Mapped[str] = mapped_column(String(120), default="")
    created_at: Ts = ts()


class NewsItem(Base):
    """Titre d'actualité lu par l'IA. Commun à tous : seuls le titre, la source et le lien sont gardés."""

    __tablename__ = "news_items"
    __table_args__ = (UniqueConstraint("symbol", "url", name="uq_news_symbol_url"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(String(600))
    source: Mapped[str] = mapped_column(String(80), default="")
    published_at: Ts = ts(index=True)
    sentiment: Mapped[float] = mapped_column(Float, default=0.0)  # de -1 (très mauvaise nouvelle) à +1
    fetched_at: Ts = ts()


class Invitation(Base):
    """Adresses autorisées à créer un compte avec Google."""

    __tablename__ = "invitations"
    email: Mapped[str] = mapped_column(String(254), primary_key=True)
    created_at: Ts = ts()
    used_at: TsN = ts_null()


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Ts = ts()
    last_seen_at: Ts = ts()
    expires_at: Ts = mapped_column(UTCDateTime)
    user_agent: Mapped[str] = mapped_column(String(200), default="")


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), index=True)
    at: Ts = ts(index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    actor: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(80))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")


# --- Marchés -----------------------------------------------------------------
class Asset(Base):
    __tablename__ = "assets"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    market: Mapped[str] = mapped_column(String(16), index=True)  # stock etf crypto forex commodity index
    currency: Mapped[str] = mapped_column(String(8))
    exchange: Mapped[str] = mapped_column(String(60), default="")
    provider: Mapped[str] = mapped_column(String(20))
    tradable: Mapped[bool] = mapped_column(Boolean, default=True)
    turnover_eur: Mapped[float | None] = mapped_column(Float, nullable=True)  # volume quotidien moyen échangé
    source: Mapped[str] = mapped_column(String(40), default="")  # comment l'actif a été découvert
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    discovered_at: Ts = ts()
    last_seen_at: Ts = ts()
    last_analyzed_at: TsN = ts_null(index=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class Favorite(Personal, Base):
    __tablename__ = "favorites"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=current_uid, server_default="1")
    symbol: Mapped[str] = mapped_column(ForeignKey("assets.symbol", ondelete="CASCADE"), primary_key=True)
    created_at: Ts = ts()


class QuoteRow(Base):
    __tablename__ = "quotes"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    price: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8))
    prev_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    as_of: Ts = mapped_column(UTCDateTime)  # heure du prix selon le fournisseur
    received_at: Ts = ts()
    provider: Mapped[str] = mapped_column(String(20))
    realtime: Mapped[bool] = mapped_column(Boolean, default=False)
    market_open: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class CandleCache(Base):
    __tablename__ = "candle_cache"
    symbol: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval: Mapped[str] = mapped_column(String(4), primary_key=True)
    payload: Mapped[bytes] = mapped_column(LargeBinary)
    bars: Mapped[int] = mapped_column(Integer)
    last_ts: Ts = mapped_column(UTCDateTime)
    provider: Mapped[str] = mapped_column(String(20))
    fetched_at: Ts = ts()


class ProviderStatus(Base):
    __tablename__ = "provider_status"
    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    last_ok_at: TsN = ts_null()
    last_error_at: TsN = ts_null()
    last_error: Mapped[str] = mapped_column(String(300), default="")
    failures: Mapped[int] = mapped_column(Integer, default=0)
    cooldown_until: TsN = ts_null()


# --- Portefeuille virtuel ----------------------------------------------------
class Portfolio(Base):
    """Un portefeuille par compte : `id` est le numéro du compte."""

    __tablename__ = "portfolio"
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=0)  # incrémenté en tête de transaction : verrou portable
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    initial_cash: Mapped[float] = mapped_column(Float, default=1000.0)
    cash: Mapped[float] = mapped_column(Float, default=1000.0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0.0)
    fees_paid: Mapped[float] = mapped_column(Float, default=0.0)
    peak_equity: Mapped[float] = mapped_column(Float, default=1000.0)
    day: Mapped[str] = mapped_column(String(10), default="")
    day_start_equity: Mapped[float] = mapped_column(Float, default=1000.0)
    created_at: Ts = ts()
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    halted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())  # coupe-circuit
    halt_reason: Mapped[str] = mapped_column(String(300), default="", server_default="")
    halted_at: TsN = ts_null()


class Position(Personal, Base):
    __tablename__ = "positions"
    __table_args__ = (UniqueConstraint("user_id", "symbol", name="uq_positions_user_symbol"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(8))
    qty: Mapped[float] = mapped_column(Float)
    avg_price: Mapped[float] = mapped_column(Float)  # prix moyen d'achat, devise de cotation
    notional_eur: Mapped[float] = mapped_column(Float)  # montant investi hors frais
    cost_eur: Mapped[float] = mapped_column(Float)  # montant investi frais compris
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    managed_by: Mapped[str] = mapped_column(String(8))  # manual | auto
    strategy: Mapped[str] = mapped_column(String(32), default="")
    opened_at: Ts = ts()
    protected_until: Ts = ts()  # dernier instant couvert par la vérification SL/TP
    last_price: Mapped[float] = mapped_column(Float)
    last_fx: Mapped[float] = mapped_column(Float)
    last_price_at: Ts = ts()


class Trade(Personal, Base):
    __tablename__ = "trades"
    __table_args__ = (UniqueConstraint("user_id", "client_order_id", name="uq_trades_user_order"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    client_order_id: Mapped[str] = mapped_column(String(120))
    executed_at: Ts = ts(index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    market: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    qty: Mapped[float] = mapped_column(Float)
    ref_price: Mapped[float] = mapped_column(Float)  # prix reçu avant slippage
    fill_price: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(8))
    fx: Mapped[float] = mapped_column(Float)
    notional_eur: Mapped[float] = mapped_column(Float)
    fee_eur: Mapped[float] = mapped_column(Float)
    slippage_eur: Mapped[float] = mapped_column(Float)
    realized_pnl_eur: Mapped[float | None] = mapped_column(Float, nullable=True)
    realized_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    origin: Mapped[str] = mapped_column(String(16))  # manual auto stop_loss take_profit
    managed_by: Mapped[str] = mapped_column(String(8))
    strategy: Mapped[str] = mapped_column(String(32), default="")
    regime: Mapped[str] = mapped_column(String(12), default="")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    quote_provider: Mapped[str] = mapped_column(String(20), default="")
    quote_as_of: TsN = ts_null()


class EquitySnapshot(Personal, Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    exposure: Mapped[float] = mapped_column(Float)
    drawdown: Mapped[float] = mapped_column(Float)


# --- NEXTRADE BRAIN ----------------------------------------------------------
class Analysis(Base):
    __tablename__ = "analyses"
    __table_args__ = (UniqueConstraint("symbol", "bar_ts"), Index("ix_analyses_created", "created_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(16))
    bar_ts: Ts = mapped_column(UTCDateTime)
    interval: Mapped[str] = mapped_column(String(4))
    created_at: Ts = ts()
    price: Mapped[float] = mapped_column(Float)
    regime: Mapped[str] = mapped_column(String(12))
    score: Mapped[float] = mapped_column(Float, index=True)
    verdict: Mapped[str] = mapped_column(String(12))  # buy | watch | avoid
    best_strategy: Mapped[str] = mapped_column(String(32), default="")
    indicators: Mapped[dict] = mapped_column(JSON, default=dict)
    signals: Mapped[list] = mapped_column(JSON, default=list)
    components: Mapped[list] = mapped_column(JSON, default=list)
    ml: Mapped[dict] = mapped_column(JSON, default=dict)


class Decision(Personal, Base):
    """Mémoire des décisions : exécutées, refusées par le Risk Manager ou abandonnées."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    side: Mapped[str] = mapped_column(String(4))
    origin: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(10))  # executed | rejected | skipped (écarté avant même de proposer l'ordre)
    amount_eur: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    checks: Mapped[list] = mapped_column(JSON, default=list)
    strategy: Mapped[str] = mapped_column(String(32), default="")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    trade_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"), nullable=True)


class Experience(Base):
    """Ce qu'un signal d'achat a réellement donné. Commun à tous les comptes : un signal ne compte qu'une fois, même suivi par dix personnes."""

    __tablename__ = "experiences"
    __table_args__ = (UniqueConstraint("symbol", "strategy", "bar_ts", name="uq_experience_signal"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    market: Mapped[str] = mapped_column(String(16))
    grp: Mapped[str] = mapped_column(String(12), index=True)
    strategy: Mapped[str] = mapped_column(String(32))
    regime: Mapped[str] = mapped_column(String(12), default="")
    bar_ts: Ts = mapped_column(UTCDateTime)
    source: Mapped[str] = mapped_column(String(8))  # trade : achat réellement tenu jusqu'à la vente | signal : suivi sans achat
    ret: Mapped[float] = mapped_column(Float)  # rendement net de frais
    at: Ts = ts(index=True)


class Lesson(Personal, Base):
    """Bilan d'une vente de l'IA : ce qui a marché ou non, et ce qu'elle en fait."""

    __tablename__ = "lessons"
    __table_args__ = (UniqueConstraint("trade_id", name="uq_lessons_trade"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    trade_id: Mapped[int] = mapped_column(Integer)
    at: Ts = ts(index=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    market: Mapped[str] = mapped_column(String(16))
    grp: Mapped[str] = mapped_column(String(12))
    strategy: Mapped[str] = mapped_column(String(32))
    regime: Mapped[str] = mapped_column(String(12), default="")
    won: Mapped[bool] = mapped_column(Boolean)
    pnl_eur: Mapped[float] = mapped_column(Float)
    ret: Mapped[float] = mapped_column(Float)
    best: Mapped[float | None] = mapped_column(Float, nullable=True)  # meilleur écart atteint pendant la détention
    worst: Mapped[float | None] = mapped_column(Float, nullable=True)
    hours: Mapped[float] = mapped_column(Float)
    tag: Mapped[str] = mapped_column(String(24))  # cause retenue, voir experience.CAUSES
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(Text, default="")  # conséquence concrète sur les prochaines décisions
    exit_price: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    review_at: TsN = ts_null()  # second regard, une fois la suite connue
    after: Mapped[float | None] = mapped_column(Float, nullable=True)  # variation de l'actif après la vente


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (UniqueConstraint("symbol", "bar_ts", "source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32))
    grp: Mapped[str] = mapped_column(String(12), index=True)
    source: Mapped[str] = mapped_column(String(40))  # "ensemble" ou "model:<id>"
    model_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    bar_ts: Ts = mapped_column(UTCDateTime)
    interval: Mapped[str] = mapped_column(String(4))
    horizon: Mapped[int] = mapped_column(Integer)
    created_at: Ts = ts()
    predicted_up: Mapped[bool] = mapped_column(Boolean)
    prob: Mapped[float | None] = mapped_column(Float, nullable=True)
    base_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_price: Mapped[float] = mapped_column(Float)
    resolved_at: TsN = ts_null(index=True)
    outcome_up: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    outcome_return: Mapped[float | None] = mapped_column(Float, nullable=True)


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"
    __table_args__ = (UniqueConstraint("strategy", "grp", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    strategy: Mapped[str] = mapped_column(String(32), index=True)
    grp: Mapped[str] = mapped_column(String(12))
    version: Mapped[int] = mapped_column(Integer)
    params: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(12))  # active | retired | rejected
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Ts = ts()
    activated_at: TsN = ts_null()
    retired_at: TsN = ts_null()
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class StrategyStat(Base):
    """Résultats hors échantillon par stratégie, famille de marché et régime ("all" = tous régimes)."""

    __tablename__ = "strategy_stats"
    strategy: Mapped[str] = mapped_column(String(32), primary_key=True)
    grp: Mapped[str] = mapped_column(String(12), primary_key=True)
    regime: Mapped[str] = mapped_column(String(12), primary_key=True)
    trades: Mapped[int] = mapped_column(Integer)
    expectancy: Mapped[float] = mapped_column(Float)  # rendement net moyen par trade
    t_stat: Mapped[float] = mapped_column(Float)
    win_rate: Mapped[float] = mapped_column(Float)
    profit_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_drawdown: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess: Mapped[float | None] = mapped_column(Float, nullable=True)  # gain moyen par trade au-delà de la simple détention
    excess_t: Mapped[float | None] = mapped_column(Float, nullable=True)
    period_start: TsN = ts_null()
    period_end: TsN = ts_null()
    updated_at: Ts = ts()


class ModelVersion(Base):
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    grp: Mapped[str] = mapped_column(String(12), index=True)
    version: Mapped[int] = mapped_column(Integer)
    algo: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12))  # active | retired | rejected
    blob: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    signature: Mapped[str] = mapped_column(String(64), default="")
    sklearn_version: Mapped[str] = mapped_column(String(20), default="")
    horizon: Mapped[int] = mapped_column(Integer)
    base_rate: Mapped[float] = mapped_column(Float)
    train_start: TsN = ts_null()
    train_end: TsN = ts_null()
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Ts = ts()
    activated_at: TsN = ts_null()
    retired_at: TsN = ts_null()


class MemoryEvent(Shared, Base):
    __tablename__ = "memory_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # learning params trade error incident
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    symbol: Mapped[str] = mapped_column(String(32), default="")
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class Backtest(Personal, Base):
    __tablename__ = "backtests"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Ts = ts()
    symbol: Mapped[str] = mapped_column(String(32))
    request: Mapped[dict] = mapped_column(JSON)
    summary: Mapped[Any] = mapped_column(JSON)


# --- Discussion --------------------------------------------------------------
class ChatMessage(Personal, Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    role: Mapped[str] = mapped_column(String(4))  # moi | ia
    text: Mapped[str] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSON, default=dict)  # carte d'ordre à confirmer, ou état précédent pour annuler


# --- Courtier ----------------------------------------------------------------
class BrokerAccount(Personal, Base):
    """Compte chez un vrai courtier. Les clés sont chiffrées et ne ressortent jamais par l'API."""

    __tablename__ = "broker_accounts"
    __table_args__ = (UniqueConstraint("user_id", "mode", name="uq_broker_accounts_mode"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(4))  # demo | live
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    created_at: Ts = ts()
    consent_at: TsN = ts_null()  # argent réel : majorité et risques confirmés
    cap_eur: Mapped[float] = mapped_column(Float, default=1000.0)  # jamais plus d'argent engagé que ce plafond
    autopilot: Mapped[bool] = mapped_column(Boolean, default=False)  # l'IA envoie sans demander
    paused: Mapped[bool] = mapped_column(Boolean, default=False)  # arrêt d'urgence
    pause_reason: Mapped[str] = mapped_column(String(300), default="")
    last_trade_id: Mapped[int] = mapped_column(Integer, default=0)  # dernière transaction virtuelle déjà traitée
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    synced_at: TsN = ts_null()
    error: Mapped[str] = mapped_column(String(300), default="")
    day: Mapped[str] = mapped_column(String(10), default="")
    day_start: Mapped[float] = mapped_column(Float, default=0.0)


class BrokerOrder(Personal, Base):
    """Un ordre passe une seule fois de « proposed » à « sending », et n'est jamais renvoyé ensuite : le courtier ne filtre pas les doublons."""

    __tablename__ = "broker_orders"
    __table_args__ = (UniqueConstraint("user_id", "mode", "client_id", name="uq_broker_orders_client"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(4))
    client_id: Mapped[str] = mapped_column(String(80))
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    ticker: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200), default="")
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[float] = mapped_column(Float)
    amount_eur: Mapped[float] = mapped_column(Float)  # estimation au moment de la proposition
    origin: Mapped[str] = mapped_column(String(8))  # manual | ia
    # proposed | sending | sent | filled | rejected | unknown | expired | cancelled
    status: Mapped[str] = mapped_column(String(10), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(String(300), default="")
    broker_id: Mapped[str] = mapped_column(String(40), default="")
    fill_qty: Mapped[float] = mapped_column(Float, default=0.0)
    fill_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Ts = ts(index=True)
    expires_at: TsN = ts_null()
    sent_at: TsN = ts_null()
    closed_at: TsN = ts_null()


# --- Moteur ------------------------------------------------------------------
class EngineState(Base):
    __tablename__ = "engine_state"
    id: Mapped[int] = mapped_column(primary_key=True)
    lease_owner: Mapped[str] = mapped_column(String(80), default="")
    lease_until: TsN = ts_null()
    heartbeat_at: TsN = ts_null()
    last_cycle_at: TsN = ts_null()
    # Ces quatre colonnes ont été reprises dans `portfolio`, une par compte. Elles ne restent que pour pouvoir revenir à la version précédente.
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    halted: Mapped[bool] = mapped_column(Boolean, default=False)
    halt_reason: Mapped[str] = mapped_column(String(300), default="")
    halted_at: TsN = ts_null()
    data_suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    data_reason: Mapped[str] = mapped_column(String(300), default="")


class EngineRun(Base):
    __tablename__ = "engine_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Ts = ts(index=True)
    finished_at: TsN = ts_null()
    runner: Mapped[str] = mapped_column(String(80))
    trigger: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12))  # running ok error interrupted
    gap_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")


class ScheduledJob(Base):
    __tablename__ = "scheduled_jobs"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_run_at: TsN = ts_null()
    last_status: Mapped[str] = mapped_column(String(300), default="")


class Setting(Personal, Base):
    __tablename__ = "settings"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=current_uid, server_default="1")
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


# --- Notifications -----------------------------------------------------------
class Notification(Personal, Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Ts = ts(index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(String(400), default="")
    url: Mapped[str] = mapped_column(String(200), default="/")
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    push_status: Mapped[str] = mapped_column(String(40), default="")


class PushSubscription(Personal, Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(600), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    created_at: Ts = ts()
    failures: Mapped[int] = mapped_column(Integer, default=0)
