"""Library logic: adding/removing books, loading them in the background,
and building the cards shown in the library panel."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from laplume.core.book import LoadedBook, load_book
from laplume.core.extraction import SUPPORTED_EXTENSIONS
from laplume.storage.config import Config
from laplume.storage.library import Library, book_status
from laplume.ui.widgets.book_card import BookInfo, pretty_title

log = logging.getLogger(__name__)


class BookLoader(QThread):
    """Extract, clean, segment and analyse a book off the GUI thread."""

    loaded = Signal(object, int)      # LoadedBook, request token
    failed = Signal(str, str, int)    # path, message, token

    def __init__(self, path: str, token: int) -> None:
        super().__init__()
        self.path, self.token = path, token

    def run(self) -> None:
        try:
            self.loaded.emit(load_book(self.path), self.token)
        except Exception as exc:
            log.warning("Ouverture impossible de %s : %s", self.path, exc)
            self.failed.emit(self.path, str(exc), self.token)


class LibraryController(QObject):
    """Owns the Library store and the background loader."""

    books_changed = Signal(list)          # list[BookInfo]
    loading = Signal(str)                 # path
    book_loaded = Signal(object)          # LoadedBook
    load_failed = Signal(str, str)        # path, message

    def __init__(self, config: Config, library: Library | None = None) -> None:
        super().__init__()
        self.config = config
        self.library = library or Library()
        self._token = 0
        self._loaders: list[BookLoader] = []

    # ── Books ────────────────────────────────────────────────────────────────
    def infos(self) -> list[BookInfo]:
        """Cards for the panel, in library order."""
        infos = []
        for path in self.library.books:
            meta = self.config.book_meta(path) if path in self.config.data.get("book_meta", {}) else {}
            pos = self.library.position(path)
            infos.append(BookInfo(path=path, title=meta.get("title") or pretty_title(Path(path).stem),
                                  author=meta.get("author", ""),
                                  format=Path(path).suffix.upper().lstrip("."), percent=pos.percent,
                                  started=pos.chunk > 0, favorite=bool(meta.get("favorite")),
                                  status=book_status(path)))
        return infos

    def notify(self) -> None:
        """Push the current cards to the panel."""
        self.books_changed.emit(self.infos())

    def add_paths(self, paths: list[str]) -> str:
        """Add files and folders (folders are scanned, not recursively). Returns the first new book."""
        first = ""
        for raw in paths:
            path = Path(raw)
            files = sorted(p for p in path.iterdir() if p.suffix.lower() in SUPPORTED_EXTENSIONS) \
                if path.is_dir() else [path]
            for file in files:
                if file.is_file() and self.library.add(str(file)) and not first:
                    first = str(file)
        self.notify()
        return first

    def remove(self, path: str) -> None:
        """Remove one book from the list."""
        self.library.remove(path)
        self.notify()

    def clear(self) -> None:
        """Empty the list (positions are kept for later)."""
        self.library.clear()
        self.notify()

    def neighbour(self, path: str, delta: int) -> str:
        """Previous/next book in display order ('' at the ends)."""
        books = [b.path for b in sorted(self.infos(), key=lambda b: not b.favorite)]
        if path not in books:
            return ""
        index = books.index(path) + delta
        return books[index] if 0 <= index < len(books) else ""

    # ── Loading ──────────────────────────────────────────────────────────────
    def open(self, path: str) -> None:
        """Load a book in the background; stale results are ignored."""
        self._token += 1
        self.library.current = path
        self.loading.emit(path)
        loader = BookLoader(path, self._token)
        loader.loaded.connect(self._on_loaded)
        loader.failed.connect(self._on_failed)
        loader.finished.connect(lambda l=loader: self._loaders.remove(l) if l in self._loaders else None)
        self._loaders.append(loader)
        loader.start()

    def _on_loaded(self, book: LoadedBook, token: int) -> None:
        if token != self._token:
            return
        meta = self.config.book_meta(book.path)
        meta.setdefault("title", book.analysis.title or pretty_title(Path(book.path).stem))
        meta.setdefault("author", "")
        self.config.save()
        self.notify()
        self.book_loaded.emit(book)

    def _on_failed(self, path: str, message: str, token: int) -> None:
        if token == self._token:
            self.load_failed.emit(path, message)

    def wait_all(self) -> None:
        """Let running loaders finish before quitting."""
        for loader in list(self._loaders):
            loader.wait(2000)
