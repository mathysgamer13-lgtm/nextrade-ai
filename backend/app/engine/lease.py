"""Bail du moteur : un seul exécutant à la fois (serveur web, GitHub Actions, terminal)."""
from __future__ import annotations

import logging
import os
import socket
import uuid
from datetime import timedelta

from sqlalchemy import or_, select, update

from ..config import get_settings
from ..db import session_scope, utcnow
from ..models import EngineRun, EngineState
from ..trading.broker import engine_state

log = logging.getLogger("nextrade.lease")
OWNER = f"{get_settings().engine_runner}:{socket.gethostname()[:20]}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


def acquire(owner: str = OWNER) -> bool:
    now = utcnow()
    with session_scope() as s:
        engine_state(s)
    with session_scope() as s:
        # Opération atomique : seule une ligne libre, expirée ou déjà à nous est mise à jour.
        r = s.execute(update(EngineState).where(
            EngineState.id == 1,
            or_(EngineState.lease_until.is_(None), EngineState.lease_until < now, EngineState.lease_owner == owner),
        ).values(lease_owner=owner, lease_until=now + timedelta(seconds=get_settings().engine_lease_seconds)))
        return r.rowcount == 1


def renew(owner: str = OWNER) -> bool:
    now = utcnow()
    with session_scope() as s:
        r = s.execute(update(EngineState).where(EngineState.id == 1, EngineState.lease_owner == owner).values(
            lease_until=now + timedelta(seconds=get_settings().engine_lease_seconds), heartbeat_at=now))
        return r.rowcount == 1


def release(owner: str = OWNER) -> None:
    with session_scope() as s:
        s.execute(update(EngineState).where(EngineState.id == 1, EngineState.lease_owner == owner).values(lease_until=utcnow() - timedelta(seconds=1)))


def mark_interrupted() -> int:
    """Le bail est à nous : toute exécution encore « en cours » a donc été coupée brutalement."""
    n = 0
    with session_scope() as s:
        for run in s.scalars(select(EngineRun).where(EngineRun.status == "running")):
            run.status, run.error, run.finished_at = "interrupted", "Processus arrêté avant la fin du cycle", utcnow()
            n += 1
    return n
