"""Library and reading positions (liseuse_memoire.json), compatible with v2.

File layout (unchanged from v2, one optional field added):
    {
      "__library__": [book paths...],
      "__current__": "book path" | null,
      "<book path>": {"chunk": 12, "total": 490, "updated": 1732812345.0}
    }
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import paths
from .config import read_json, write_json_atomic

log = logging.getLogger(__name__)

LIBRARY_KEY = "__library__"
CURRENT_KEY = "__current__"
TEST_ENTRIES = {"/tmp/livre_test.txt"}

BOOK_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".pdf", ".docx", ".epub", ".odt",
    ".html", ".htm", ".rtf", ".csv",
}


@dataclass
class Position:
    """Reading position inside one book."""

    chunk: int = 0
    total: int = 0
    updated: float = 0.0

    @property
    def percent(self) -> int:
        """Progress as an integer percentage."""
        return int(self.chunk / self.total * 100) if self.total else 0


def book_status(path: str) -> str:
    """'ok', 'missing' (file deleted) or 'unavailable' (drive unplugged)."""
    if Path(path).exists():
        return "ok"
    return "missing" if paths.drive_is_present(path) else "unavailable"


class Library:
    """Ordered list of books plus the last reading position of each."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.MEMORY_FILE
        self._data: dict = read_json(self.path, {})
        self._data.setdefault(LIBRARY_KEY, [])

    # ── Books ────────────────────────────────────────────────────────────────
    @property
    def books(self) -> list[str]:
        """Book paths in display order."""
        return list(self._data.get(LIBRARY_KEY, []))

    def __iter__(self) -> Iterator[str]:
        return iter(self.books)

    def __len__(self) -> int:
        return len(self.books)

    def find(self, book_path: str) -> str:
        """Stored spelling of *book_path* (slashes and case may differ), or ''."""
        wanted = os.path.normcase(os.path.normpath(book_path))
        for book in self.books:
            if os.path.normcase(os.path.normpath(book)) == wanted:
                return book
        return ""

    def add(self, book_path: str) -> bool:
        """Append a book; return False when it was already present."""
        books = self._data.setdefault(LIBRARY_KEY, [])
        if book_path in books or self.find(book_path):
            return False
        books.append(book_path)
        self.save()
        return True

    def remove(self, book_path: str) -> None:
        """Remove a book from the list (its position is forgotten too)."""
        books = self._data.setdefault(LIBRARY_KEY, [])
        if book_path in books:
            books.remove(book_path)
        self._data.pop(book_path, None)
        if self._data.get(CURRENT_KEY) == book_path:
            self._data[CURRENT_KEY] = None
        self.save()

    def clear(self) -> None:
        """Empty the list but keep reading positions for later re-adds."""
        self._data[LIBRARY_KEY] = []
        self._data[CURRENT_KEY] = None
        self.save()

    @property
    def current(self) -> str | None:
        """Book that was open last."""
        return self._data.get(CURRENT_KEY)

    @current.setter
    def current(self, book_path: str | None) -> None:
        self._data[CURRENT_KEY] = book_path
        self.save()

    # ── Positions ────────────────────────────────────────────────────────────
    def position(self, book_path: str) -> Position:
        """Return the stored position of a book (zero when unknown)."""
        raw = self._data.get(book_path) or {}
        return Position(int(raw.get("chunk", 0)), int(raw.get("total", 0)),
                        float(raw.get("updated", 0.0)))

    def set_position(self, book_path: str, chunk: int, total: int, save: bool = True) -> None:
        """Remember where the reader stopped in a book."""
        self._data[book_path] = {"chunk": int(chunk), "total": int(total), "updated": time.time()}
        if save:
            self.save()

    # ── Maintenance ──────────────────────────────────────────────────────────
    def prune(self) -> list[str]:
        """Drop test entries and deleted files; keep books on unplugged drives."""
        removed: list[str] = []
        for book in self.books:
            if book in TEST_ENTRIES or book_status(book) == "missing":
                removed.append(book)
        for key in list(self._data):
            if key.startswith("__"):
                continue
            if key in TEST_ENTRIES or (key not in self.books and book_status(key) == "missing"):
                removed.append(key)
        for book in set(removed):
            if book in self._data.get(LIBRARY_KEY, []):
                self._data[LIBRARY_KEY].remove(book)
            self._data.pop(book, None)
        if self._data.get(CURRENT_KEY) in removed:
            self._data[CURRENT_KEY] = None
        if removed:
            self.save()
            log.info("Bibliothèque nettoyée : %d entrée(s) retirée(s)", len(set(removed)))
        return sorted(set(removed))

    def save(self) -> None:
        """Persist the library to disk."""
        try:
            write_json_atomic(self.path, self._data)
        except OSError as exc:
            log.error("Sauvegarde de la bibliothèque impossible : %s", exc)

    def raw(self) -> dict:
        """Underlying dict (used by migration and tests)."""
        return self._data
