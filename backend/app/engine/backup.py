"""Sauvegarde logique chiffrée, indépendante du type de base (SQLite ou PostgreSQL)."""
from __future__ import annotations

import base64
import gzip
import json
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import LargeBinary, func, insert, select, text

from ..config import get_settings
from ..db import Base, UTCDateTime, get_engine, utcnow

# Reconstituable ou éphémère : inutile de l'archiver.
SKIP = {"candle_cache", "analyses", "quotes", "engine_runs", "login_attempts", "user_sessions", "alembic_version"}


def _tables():
    from .. import models  # noqa: F401
    return [t for t in Base.metadata.sorted_tables if t.name not in SKIP]


def export() -> bytes:
    key = get_settings().backup_key
    if not key:
        raise RuntimeError("BACKUP_KEY est vide : une sauvegarde non chiffrée exposerait vos données")
    data: dict = {"format": 1, "created_at": utcnow().isoformat(), "tables": {}}
    with get_engine().connect() as c:
        for t in _tables():
            rows = []
            for r in c.execute(select(t)).mappings():
                rows.append({k: {"$b": base64.b64encode(v).decode()} if isinstance(v, bytes) else {"$t": v.isoformat()} if isinstance(v, datetime) else v
                             for k, v in r.items()})
            data["tables"][t.name] = rows
    return Fernet(key).encrypt(gzip.compress(json.dumps(data, ensure_ascii=False).encode()))


def write(folder: str = "backups") -> Path:
    p = Path(folder)
    p.mkdir(parents=True, exist_ok=True)
    f = p / f"nextrade-{utcnow():%Y%m%d-%H%M%S}.bak"
    f.write_bytes(export())
    return f


def restore(path: str, force: bool = False) -> dict:
    try:
        data = json.loads(gzip.decompress(Fernet(get_settings().backup_key).decrypt(Path(path).read_bytes())))
    except InvalidToken as e:
        raise RuntimeError("Clé incorrecte ou fichier altéré") from e
    tables = _tables()
    out = {}
    with get_engine().begin() as c:  # tout ou rien
        used = sum(c.execute(select(func.count()).select_from(t)).scalar() or 0 for t in tables if t.name in ("users", "trades"))
        if used and not force:
            raise RuntimeError("La base contient déjà des données. Relancez avec --force pour les remplacer.")
        for t in reversed(tables):
            c.execute(t.delete())
        for t in tables:
            rows = []
            for r in data["tables"].get(t.name, []):
                row = {}
                for k, v in r.items():
                    if k not in t.c:
                        continue
                    if isinstance(v, dict) and set(v) == {"$b"} and isinstance(t.c[k].type, LargeBinary):
                        v = base64.b64decode(v["$b"])
                    elif isinstance(v, dict) and set(v) == {"$t"} and isinstance(t.c[k].type, UTCDateTime):
                        v = datetime.fromisoformat(v["$t"])
                    row[k] = v
                rows.append(row)
            for i in range(0, len(rows), 500):
                c.execute(insert(t), rows[i:i + 500])
            out[t.name] = len(rows)
            if c.dialect.name == "postgresql" and "id" in t.c and rows and t.name not in ("portfolio", "engine_state"):
                c.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), (SELECT MAX(id) FROM {t.name}))"))
    return out
