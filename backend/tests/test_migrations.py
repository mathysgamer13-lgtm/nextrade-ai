"""Le schéma créé par les migrations doit être exactement celui attendu par le code."""
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text

from app.db import Base, get_engine


def test_migrations_a_jour():
    eng = get_engine()
    if eng.dialect.name == "postgresql":
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    else:
        Base.metadata.drop_all(eng)
    env = os.environ | {"DATABASE_URL": eng.url.render_as_string(hide_password=False)}
    for cmd in (["upgrade", "head"], ["check"], ["downgrade", "base"], ["upgrade", "head"]):
        r = subprocess.run([sys.executable, "-m", "alembic", *cmd], cwd=Path(__file__).parents[1], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
    if eng.dialect.name == "postgresql":
        with eng.connect() as c:
            ouvertes = c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND NOT rowsecurity")).scalars().all()
            assert ouvertes == []  # aucune table lisible par l'API publique de Supabase
