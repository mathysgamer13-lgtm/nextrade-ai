"""Mémoire persistante de NEXTRADE BRAIN."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import MemoryEvent


def remember(s: Session, kind: str, title: str, detail: str = "", symbol: str = "", data: dict | None = None) -> None:
    """kind : learning | params | trade | error | incident"""
    s.add(MemoryEvent(kind=kind, title=title[:200], detail=detail, symbol=symbol, data=data or {}))
