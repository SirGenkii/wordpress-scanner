"""Cooperative checkpoints owned by the one managed collection thread."""
from contextlib import contextmanager
from contextvars import ContextVar
import time


_POLICY = ContextVar("managed_collection_schedule", default=None)


@contextmanager
def collection_schedule(callback, *, pages=8, interval=2):
    if type(pages) is not int or not 1 <= pages <= 50:
        raise ValueError("Taille de checkpoint invalide")
    token = _POLICY.set({"callback": callback, "pages": pages, "interval": interval, "last_tick": None})
    try:
        yield
    finally:
        _POLICY.reset(token)


def checkpoint_limit(explicit=None):
    if explicit is not None and (type(explicit) is not int or explicit < 1):
        raise ValueError("stop_after doit être un entier positif")
    policy = _POLICY.get()
    return explicit if policy is None else min(explicit or policy["pages"], policy["pages"])


def scheduled_collection():
    return _POLICY.get() is not None


def background_checkpoint(store, *, deadline=None):
    policy = _POLICY.get()
    if policy is None or store.db.in_transaction:
        return
    clock = time.monotonic()
    # A provider turn is hard-bounded to thirty seconds. Do not spend the
    # remaining public tranche on a newly started turn near its own deadline.
    if deadline is not None and deadline - clock < 35:
        return
    if policy["last_tick"] is not None and clock - policy["last_tick"] < policy["interval"]:
        return
    policy["last_tick"] = clock
    try:
        policy["callback"](store)
    finally:
        policy["last_tick"] = time.monotonic()
