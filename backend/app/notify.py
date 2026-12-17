"""Notifications : enregistrées en base, puis envoyées en push (VAPID) aux appareils abonnés."""
from __future__ import annotations

import json
import logging
import threading
from urllib.parse import urlparse

from pywebpush import WebPushException, webpush
from sqlalchemy import select

from .app_settings import load
from .config import get_settings
from .db import session_scope, utcnow
from .models import Notification, PushSubscription
from .tenant import OWNER_ID, acting, uid_or_none

log = logging.getLogger("nextrade.notify")
# Seuls les services de push officiels sont contactés : une adresse arbitraire permettrait de viser un réseau interne.
PUSH_HOSTS = ("web.push.apple.com", "push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
              "notify.windows.com")


def valid_endpoint(url: str) -> bool:
    u = urlparse(url)
    host = u.hostname or ""
    return u.scheme == "https" and u.port in (None, 443) and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


def push_configured() -> bool:
    c = get_settings()
    return bool(c.vapid_public_key and c.vapid_private_key)


def notify(kind: str, title: str, body: str = "", url: str = "/", dedupe_minutes: int = 0) -> int | None:
    """Enregistre et envoie au compte en cours, ou au propriétaire s'il s'agit du moteur. Ne lève jamais : une notification perdue ne doit pas
    interrompre le moteur."""
    from datetime import timedelta
    uid = uid_or_none() or OWNER_ID
    try:
        with acting(uid), session_scope() as s:
            if dedupe_minutes and s.scalar(select(Notification.id).where(
                    Notification.kind == kind, Notification.title == title[:160],
                    Notification.at > utcnow() - timedelta(minutes=dedupe_minutes)).limit(1)):
                return None
            wanted = getattr(load(s, "notify"), kind, True)
            n = Notification(kind=kind, title=title[:160], body=body[:400], url=url[:200], push_status="désactivé" if not wanted else "")
            s.add(n)
            s.flush()
            nid = n.id
        if wanted:
            threading.Thread(target=_push, args=(nid, uid), daemon=True).start() if get_settings().engine_runner == "web" else _push(nid, uid)
        return nid
    except Exception:
        log.exception("Notification perdue : %s", title)
        return None


def _push(nid: int, uid: int) -> None:
    try:
        with acting(uid):
            send_push(nid)
    except Exception:
        log.exception("Envoi push impossible")


def send_push(nid: int) -> dict:
    c = get_settings()
    with session_scope() as s:
        n = s.get(Notification, nid)
        subs = list(s.scalars(select(PushSubscription)))
        payload = json.dumps({"title": n.title, "body": n.body, "url": n.url, "tag": f"{n.kind}-{n.id}"})
    if not push_configured() or not subs:
        status, sent = "push non configuré" if not push_configured() else "aucun appareil", 0
    else:
        sent, errors = 0, []
        for sub in subs:
            try:
                webpush({"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}}, data=payload,
                        vapid_private_key=c.vapid_private_key, vapid_claims={"sub": c.vapid_subject}, ttl=3600, timeout=10)
                sent += 1
            except WebPushException as e:
                code = e.response.status_code if e.response is not None else 0
                errors.append(str(code or "réseau"))
                with session_scope() as s:
                    row = s.get(PushSubscription, sub.id)
                    if row and (code in (404, 410) or row.failures >= 10):
                        s.delete(row)  # abonnement expiré ou révoqué depuis l'iPhone
                    elif row:
                        row.failures += 1
            except Exception as e:
                errors.append(type(e).__name__)
        status = f"envoyé à {sent} appareil(s)" if sent else "échec : " + ", ".join(errors)[:28]
    with session_scope() as s:
        row = s.get(Notification, nid)
        if row:
            row.push_status = status[:40]
    return {"sent": sent, "status": status}
