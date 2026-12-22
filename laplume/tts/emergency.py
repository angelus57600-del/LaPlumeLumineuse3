"""Emergency stop: one call silences everything that can speak.

Players, reading and test workers register themselves here when they are
created. Only weak references are kept, so registering never keeps a finished
worker alive.
"""
from __future__ import annotations

import logging
import weakref

log = logging.getLogger(__name__)

_SOURCES: "weakref.WeakSet" = weakref.WeakSet()


def register(source) -> None:
    """Add an object whose ``stop()`` silences it."""
    _SOURCES.add(source)


def stop_everything(keep=None) -> None:
    """Stop every voice now, whatever started it (*keep* excepted).

    Also called before a new voice starts, so that two never speak together.
    Each source is stopped even if another one fails.
    """
    for source in list(_SOURCES):
        if source is keep:
            continue
        try:
            source.stop()
        except RuntimeError:            # Qt object already destroyed
            _SOURCES.discard(source)
        except Exception:
            log.exception("Arrêt d'urgence : %r ne répond pas", source)
