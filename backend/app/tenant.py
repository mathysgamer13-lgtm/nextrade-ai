"""Cloisonnement des comptes.

Chaque requête et chaque étape du moteur agit pour un compte précis. Toute lecture, modification ou suppression d'une
table personnelle est filtrée ici, automatiquement : un oubli dans une route ne peut pas montrer les données d'un autre.
Sans compte désigné, l'accès à une table personnelle est refusé.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import Integer, event, or_
from sqlalchemy.orm import Mapped, Session, declared_attr, mapped_column, with_loader_criteria

OWNER_ID = 1  # le propriétaire de l'installation
EVERYONE = -1  # entretien de la base et décomptes du moteur uniquement
_uid: ContextVar[int | None] = ContextVar("compte", default=None)


class NoTenant(RuntimeError):
    pass


def set_uid(uid: int | None) -> None:
    _uid.set(uid)


def uid_or_none() -> int | None:
    u = _uid.get()
    return None if u == EVERYONE else u


def current_uid() -> int:
    u = uid_or_none()
    if u is None:
        raise NoTenant("Aucun compte désigné pour cette opération")
    return u


@contextmanager
def acting(uid: int):
    token = _uid.set(uid)
    try:
        yield uid
    finally:
        _uid.reset(token)


class Personal:
    """Donnée appartenant à un compte."""

    @declared_attr
    def user_id(cls) -> Mapped[int]:
        return mapped_column(Integer, default=current_uid, server_default="1", index=True)


class Shared:
    """Donnée commune (user_id vide) ou personnelle."""

    @declared_attr
    def user_id(cls) -> Mapped[int | None]:
        return mapped_column(Integer, nullable=True, index=True)


@event.listens_for(Session, "do_orm_execute")
def _scope(state) -> None:
    if not (state.is_select or state.is_update or state.is_delete) or state.is_column_load:
        return
    uid = _uid.get()
    if uid == EVERYONE:
        return
    if uid is None:
        if any(issubclass(m.class_, Personal) for m in state.all_mappers):
            raise NoTenant("Aucun compte désigné pour cette lecture")
        uid = 0  # sous-requêtes comprises : aucun compte ne porte ce numéro
    state.statement = state.statement.options(
        with_loader_criteria(Personal, lambda c: c.user_id == uid, include_aliases=True),
        with_loader_criteria(Shared, lambda c: or_(c.user_id == uid, c.user_id.is_(None)), include_aliases=True))
