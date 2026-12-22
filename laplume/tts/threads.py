"""Background threads nobody listens to any more.

Destroying a QThread that still runs closes the whole program. ``finished`` is
emitted slightly before the thread really ends, so it is not a safe moment to
drop the last reference: only ``wait()`` tells. Call these from the interface.
"""
from __future__ import annotations

from PySide6.QtCore import QThread

_KEPT: list[QThread] = []


def keep_until_finished(thread: QThread) -> None:
    """Hold a reference to *thread* until it has really ended."""
    _KEPT[:] = [kept for kept in _KEPT if not kept.wait(0)]
    if thread not in _KEPT and not thread.wait(0):
        _KEPT.append(thread)


def wait_for_all(milliseconds: int) -> None:
    """Before the program closes."""
    for thread in list(_KEPT):
        thread.wait(milliseconds)
