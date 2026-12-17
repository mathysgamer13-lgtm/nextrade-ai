"""Le schéma créé par les migrations doit être exactement celui attendu par le code, et une mise à jour ne doit rien perdre."""
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text

from app.db import Base, get_engine


def alembic(eng, *cmd):
    env = os.environ | {"DATABASE_URL": eng.url.render_as_string(hide_password=False)}
    r = subprocess.run([sys.executable, "-m", "alembic", *cmd], cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def vide(eng):
    if eng.dialect.name == "postgresql":
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    else:
        Base.metadata.drop_all(eng)


def test_migrations_a_jour():
    eng = get_engine()
    vide(eng)
    for cmd in (["upgrade", "head"], ["check"], ["downgrade", "base"], ["upgrade", "head"]):
        alembic(eng, *cmd)
    if eng.dialect.name == "postgresql":
        with eng.connect() as c:
            ouvertes = c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity")).scalars().all()
            assert ouvertes == []  # aucune table lisible par l'API publique de Supabase


NOW = "2026-12-17 13:43:00+00:00"
V1 = f"""
INSERT INTO users (id, email, password_hash, preferences, created_at) VALUES (1, 'moi@exemple.fr', 'x', '{{}}', '{NOW}');
INSERT INTO assets (symbol, name, market, currency, exchange, provider, tradable, source, active, discovered_at, last_seen_at, failures) VALUES ('PEPEUSDT', 'Pepe', 'crypto', 'USDT', '', 'binance', true, '', true, '{NOW}', '{NOW}', 0);
INSERT INTO portfolio (id, version, currency, initial_cash, cash, realized_pnl, fees_paid, peak_equity, day, day_start_equity, created_at) VALUES (1, 7, 'EUR', 1000, 100.86, 0, 0.58, 1027.5, '2026-12-17', 1000, '{NOW}');
INSERT INTO engine_state (id, lease_owner, ai_enabled, halted, halt_reason, data_suspended, data_reason) VALUES (1, '', true, false, '', false, '');
INSERT INTO positions (symbol, market, currency, qty, avg_price, notional_eur, cost_eur, stop_loss, managed_by, strategy, opened_at, protected_until, last_price, last_fx, last_price_at) VALUES ('PEPEUSDT', 'crypto', 'USDT', 5, 12, 60.42, 60.48, 11, 'auto', 'momentum', '{NOW}', '{NOW}', 12.1, 0.9, '{NOW}');
INSERT INTO trades (client_order_id, executed_at, symbol, market, side, qty, ref_price, fill_price, currency, fx, notional_eur, fee_eur, slippage_eur, origin, managed_by, strategy, regime, reason, quote_provider) VALUES ('auto:buy:PEPEUSDT:1', '{NOW}', 'PEPEUSDT', 'crypto', 'buy', 5, 12, 12, 'USDT', 0.9, 60.42, 0.06, 0, 'auto', 'auto', 'momentum', 'bull', '', 'binance');
INSERT INTO settings (key, value) VALUES ('risk', '{{"max_position": 0.25}}');
INSERT INTO favorites (symbol, created_at) VALUES ('PEPEUSDT', '{NOW}');
INSERT INTO notifications (at, kind, title, body, url, read, push_status) VALUES ('{NOW}', 'buy', 'Achat', '', '/', false, '');
INSERT INTO memory_events (at, kind, title, detail, symbol, data) VALUES ('{NOW}', 'params', 'IA activée', '', '', '{{}}'), ('{NOW}', 'learning', 'Séance', '', '', '{{}}');
"""


def test_mise_a_jour_sans_rien_perdre(client):
    """Une installation déjà utilisée passe à plusieurs comptes : tout ce que possédait le propriétaire lui reste."""
    eng = get_engine()
    vide(eng)
    alembic(eng, "upgrade", "0001")
    with eng.begin() as c:
        for q in V1.strip().split(";\n"):
            c.exec_driver_sql(q.rstrip(";"))
    alembic(eng, "upgrade", "head")

    from app.app_settings import load
    from app.db import session_scope
    from app.models import Favorite, MemoryEvent, Notification, Portfolio, Position, Trade, User
    from app.tenant import acting
    from sqlalchemy import select
    with acting(1), session_scope() as s:
        pf = s.get(Portfolio, 1)
        assert (pf.cash, pf.peak_equity, pf.ai_enabled, pf.version) == (100.86, 1027.5, True, 7)
        p = s.scalar(select(Position))
        assert (p.symbol, p.qty, p.stop_loss, p.user_id) == ("PEPEUSDT", 5, 11, 1)
        assert s.scalar(select(Trade)).client_order_id == "auto:buy:PEPEUSDT:1" and load(s, "risk").max_position == 0.25
        assert s.scalar(select(Favorite)).symbol == "PEPEUSDT" and s.scalar(select(Notification)).title == "Achat"
        assert s.get(User, 1).role == "owner"
    with acting(2), session_scope() as s:
        assert [m.title for m in s.scalars(select(MemoryEvent))] == ["Séance"]
        for m in (Position, Trade, Favorite, Notification):
            assert s.scalar(select(m)) is None
        assert load(s, "risk").max_position == 0.20
    alembic(eng, "downgrade", "0001")
    with eng.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM positions")).scalar() == 1
        assert c.execute(text("SELECT ai_enabled FROM engine_state")).scalar()
