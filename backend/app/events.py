"""Ce que fait le moteur, au moment où il le fait. Sert à l'écran « En direct » ; rien d'important n'en dépend."""
from __future__ import annotations

from collections import deque
from typing import Callable

from .db import utcnow
from .tenant import uid_or_none

listeners: list[Callable[[dict, int | None], None]] = []
recent: deque[tuple[dict, int | None]] = deque(maxlen=60)  # pour qui ouvre l'écran en cours de cycle


def emit(kind: str, title: str, detail: str = "", symbol: str = "", **data) -> None:
    uid = uid_or_none()
    msg = {"type": "activity", "kind": kind, "at": utcnow().isoformat(), "title": title, "detail": detail, "symbol": symbol, "data": data}
    recent.append((msg, uid))
    for fn in listeners:
        try:
            fn(msg, uid)
        except Exception:  # un écran fermé au mauvais moment ne doit pas gêner le moteur
            pass
