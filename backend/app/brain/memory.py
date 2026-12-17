"""Mémoire persistante de NEXTRADE BRAIN."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import MemoryEvent
from ..tenant import uid_or_none


def remember(s: Session, kind: str, title: str, detail: str = "", symbol: str = "", data: dict | None = None, shared: bool = False) -> None:
    """kind : learning | params | trade | error | incident. Rattaché au compte en cours, sauf si `shared`."""
    s.add(MemoryEvent(kind=kind, title=title[:200], detail=detail, symbol=symbol, data=data or {}, user_id=None if shared else uid_or_none()))
