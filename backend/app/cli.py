"""Commandes d'exploitation : python -m app.cli <commande>"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import sys
from datetime import timedelta


def vapid() -> tuple[str, str]:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    k = ec.generate_private_key(ec.SECP256R1())
    b = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=").decode()  # noqa: E731
    return b(k.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)), b(k.private_numbers().private_value.to_bytes(32, "big"))


def cmd_secrets(_):
    import secrets

    from cryptography.fernet import Fernet
    pub, priv = vapid()
    print(f"SECRET_KEY={secrets.token_urlsafe(36)}\nSETUP_TOKEN={secrets.token_urlsafe(24)}\nENGINE_TOKEN={secrets.token_urlsafe(32)}\n"
          f"BACKUP_KEY={Fernet.generate_key().decode()}\nVAPID_PUBLIC_KEY={pub}\nVAPID_PRIVATE_KEY={priv}")


def cmd_tick(a):
    """Un cycle. Avec --if-stale, ne fait rien tant que le serveur principal travaille : sert de secours et de surveillance."""
    from .api.system import engine_clock
    from .db import session_scope
    from .engine.cycle import run_cycle
    from .notify import notify
    from .data.service import get_market_data
    get_market_data().load_cooldowns()
    with session_scope() as s:
        e = engine_clock(s)
    age = e["age_seconds"]
    if a.if_stale and age is not None and age < a.if_stale:
        print(f"Moteur principal en marche, dernier cycle il y a {age:.0f} s")
        return 0
    if a.if_stale and age is not None:
        notify("engine", "Moteur principal arrêté", f"Aucun cycle depuis {age / 60:.0f} minutes. Le moteur de secours prend le relais.", "/serveur", dedupe_minutes=360)
    r = run_cycle("backup" if a.if_stale else "cli", time_budget=a.budget)
    print(json.dumps(r, ensure_ascii=False, indent=1, default=str))
    return 1 if r["status"] == "error" else 0


def cmd_loop(_):
    import asyncio

    from .engine.loop import engine_loop
    asyncio.run(engine_loop(asyncio.Event()))


def cmd_learn(a):
    from .data.universe import discover, seed
    from .data.service import get_market_data
    from .engine.cycle import due
    from .engine.loop import maybe_learn
    if a.if_due and not due("learning", timedelta(days=6)):
        print("Séance récente : rien à faire")
        return 0
    md = get_market_data()
    seed(md)
    discover(md, 2)
    print(json.dumps(maybe_learn(force=True), ensure_ascii=False, indent=1, default=str))


def cmd_backup(a):
    from .engine.backup import write
    from .engine.cycle import done
    f = write(a.folder)
    done("backup", f.name)
    print(f)


def cmd_restore(a):
    from .engine.backup import restore
    print(json.dumps(restore(a.file, a.force), indent=1))


def cmd_doctor(_):
    """Vérifie en conditions réelles chaque service dont dépend l'application."""
    import time

    import httpx

    from .config import get_settings
    from .data.service import MarketData
    from .db import session_scope
    from sqlalchemy import text
    bad = 0

    def check(name, fn, critical=True):
        nonlocal bad
        t = time.monotonic()
        try:
            print(f"OK    {name:<28} {fn()}  ({time.monotonic() - t:.1f} s)")
        except Exception as e:
            bad += critical
            print(f"ÉCHEC {name:<28} {type(e).__name__}: {str(e)[:160]}")

    def db():
        with session_scope() as s:
            return s.execute(text("SELECT COUNT(*) FROM assets")).scalar(), "actifs en base"
    check("Base de données", db)
    md = MarketData()
    show = lambda q: f"{q.price:g} {q.currency}, daté de {q.age_seconds:.0f} s"  # noqa: E731
    check("Binance, cours", lambda: show(md.providers["binance"].quote("BTCUSDT")))
    check("Binance, bougies 4 h", lambda: f"{len(md.providers['binance'].candles('BTCUSDT', '4h', 300).df)} bougies")
    check("Kraken (secours)", lambda: show(md.providers["kraken"].quote("BTCUSDT")), False)
    for s_ in ("AAPL", "MC.PA", "EURUSD=X", "GC=F", "^FCHI"):
        check(f"Yahoo, {s_}", lambda s_=s_: show(md.providers["yahoo"].quote(s_)))
    check("Yahoo, bougies 1 j", lambda: f"{len(md.providers['yahoo'].candles('AAPL', '1d', 500).df)} bougies")
    check("Yahoo, découverte", lambda: f"{len(md.providers['yahoo'].discover_region('fr'))} actions françaises", False)
    check("Yahoo, recherche", lambda: [a.symbol for a in md.providers["yahoo"].search("airbus", 3)], False)
    check("Taux BCE (secours)", lambda: httpx.get(get_settings().frankfurter_rest + "/latest", params={"base": "EUR", "symbols": "USD"}, timeout=10).raise_for_status().json()["rates"], False)
    print("Tout fonctionne." if not bad else f"{bad} service(s) indispensable(s) en échec.")
    return 1 if bad else 0


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    p = argparse.ArgumentParser(prog="app.cli")
    sub = p.add_subparsers(required=True)
    c = sub.add_parser("secrets", help="génère tous les secrets"); c.set_defaults(fn=cmd_secrets)
    c = sub.add_parser("tick", help="exécute un cycle"); c.set_defaults(fn=cmd_tick)
    c.add_argument("--if-stale", type=int, default=0, metavar="SECONDES")
    c.add_argument("--budget", type=float, default=400)
    c = sub.add_parser("loop", help="moteur seul, en continu"); c.set_defaults(fn=cmd_loop)
    c = sub.add_parser("learn", help="séance d'apprentissage"); c.set_defaults(fn=cmd_learn)
    c.add_argument("--if-due", action="store_true")
    c = sub.add_parser("backup"); c.set_defaults(fn=cmd_backup)
    c.add_argument("folder", nargs="?", default="backups")
    c = sub.add_parser("restore"); c.set_defaults(fn=cmd_restore)
    c.add_argument("file"); c.add_argument("--force", action="store_true")
    c = sub.add_parser("doctor", help="vérifie tous les fournisseurs"); c.set_defaults(fn=cmd_doctor)
    a = p.parse_args(argv)
    if a.fn in (cmd_tick, cmd_loop, cmd_learn):
        from .bootstrap import ensure_rows
        ensure_rows()
    return a.fn(a) or 0


if __name__ == "__main__":
    raise SystemExit(main())
