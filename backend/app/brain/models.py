"""Stockage signé et chargement des modèles prédictifs."""
from __future__ import annotations

import hashlib
import hmac
import io
import logging

import joblib
import numpy as np
import pandas as pd
import sklearn
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ModelVersion

log = logging.getLogger("nextrade.models")

FEATURES = ["rsi", "macd_norm", "dist20", "dist50", "dist200", "slope50", "roc5n", "roc20n", "roc60n", "vol_rank", "adx",
            "volume_ratio", "zscore20", "range_pos", "drawdown60", "atr_pct"]
HORIZON = {"crypto": 12, "classic": 10}  # bougies : 2 jours en crypto (4 h), 2 semaines ailleurs (1 j)


def model_matrix(f: pd.DataFrame) -> pd.DataFrame:
    x = f.copy()
    for n in (5, 20, 60):  # rendements rapportés à la volatilité, pour comparer des actifs différents
        x[f"roc{n}n"] = x[f"roc{n}"] / (x["vol20"] * np.sqrt(n)).replace(0, np.nan)
    return x[FEATURES].replace([np.inf, -np.inf], np.nan).clip(-50, 100)


def _sign(blob: bytes) -> str:
    return hmac.new(get_settings().secret_key.encode(), blob, hashlib.sha256).hexdigest()


def dump(model) -> tuple[bytes, str]:
    buf = io.BytesIO()
    joblib.dump(model, buf, compress=6)
    blob = buf.getvalue()
    return blob, _sign(blob)


def load(row: ModelVersion):
    """Vérifie la signature AVANT de désérialiser : un modèle altéré en base pourrait exécuter du code."""
    if not row.blob or not hmac.compare_digest(_sign(row.blob), row.signature):
        raise ValueError("Signature du modèle invalide : modèle ignoré")
    if row.sklearn_version != sklearn.__version__:
        raise ValueError(f"Modèle entraîné avec scikit-learn {row.sklearn_version}, version installée {sklearn.__version__}")
    return joblib.load(io.BytesIO(row.blob))


_cache: dict[int, object] = {}


def active_model(s: Session, grp: str):
    """Rend (ligne, modèle) ou (None, None). Aucun modèle validé est une situation normale."""
    # Le blob n'est téléchargé que s'il n'est pas déjà en mémoire.
    mid = s.scalar(select(ModelVersion.id).where(ModelVersion.grp == grp, ModelVersion.status == "active"))
    if mid is None:
        return None, None
    if mid not in _cache:
        row = s.get(ModelVersion, mid)
        try:
            _cache[mid] = (load(row), {"id": row.id, "version": row.version, "algo": row.algo, "base_rate": row.base_rate, "horizon": row.horizon})
        except Exception as e:
            log.error("Modèle %s : %s", mid, e)
            _cache[mid] = (None, {"id": mid, "error": str(e)})
        while len(_cache) > 4:
            _cache.pop(next(iter(_cache)))
    model, info = _cache[mid]
    return info, model
