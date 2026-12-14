"""Left panel: search, the books grouped by folder (favourites first), add buttons."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QVBoxLayout, QWidget)

from laplume.ui import theme

from .book_card import BookInfo, BookRow, GroupHeader
from .icon_button import IconButton

ACTIONS = (("notes", "Notes et favoris…"), ("characters", "Fiche personnages…"),
           ("summary", "Résumé…"), (None, None), ("remove", "Retirer de la liste"),
           ("clear", "Vider la liste…"))


class LibraryPanel(QWidget):
    """Library list with search and a right-click menu per book."""

    book_selected = Signal(str)
    add_files_requested = Signal()
    add_folder_requested = Signal()
    action_requested = Signal(str, str)     # action, book path

    WIDTH = 280

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LibraryPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._books: list[BookInfo] = []
        self._current = ""
        s = theme.SPACE
        layout = QVBoxLayout(self)
        layout.setContentsMargins(s["l"], s["l"], s["l"], s["l"])
        layout.setSpacing(s["m"])

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(s["xs"])
        title = QLabel("Bibliothèque")
        title.setObjectName("PanelTitle")
        self.btn_clear = IconButton("list-x", "Vider la bibliothèque", size=17)
        self.btn_clear.clicked.connect(lambda: self.action_requested.emit("clear", ""))
        self.btn_clear.setEnabled(False)
        header.addWidget(title, 1)
        header.addWidget(self.btn_clear)
        layout.addLayout(header)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher un livre (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._rebuild)
        self.search.setAccessibleName("Rechercher un livre")
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemClicked.connect(self._on_click)
        self.list.itemActivated.connect(self._on_click)
        layout.addWidget(self.list, 1)

        self.empty = QLabel("Aucun livre.\nAjoutez des fichiers ou glissez-les dans la fenêtre.")
        self.empty.setObjectName("Muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        buttons = QVBoxLayout()
        buttons.setSpacing(s["s"])
        self.btn_files = QPushButton("Ajouter des fichiers")
        self.btn_files.setObjectName("Primary")
        self.btn_folder = QPushButton("Ajouter un dossier")
        for btn, icon, signal in ((self.btn_files, "file-plus", self.add_files_requested),
                                  (self.btn_folder, "folder-plus", self.add_folder_requested)):
            btn.setIconSize(QSize(16, 16))
            btn.clicked.connect(signal.emit)
            btn.setProperty("icon_name", icon)
            buttons.addWidget(btn)
        layout.addLayout(buttons)

        theme.manager().changed.connect(self._refresh_icons)
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        for btn in (self.btn_files, self.btn_folder):
            color = "accent_text" if btn is self.btn_files else "text"
            btn.setIcon(theme.manager().icon(btn.property("icon_name"), color, 16))

    # ── Content ──────────────────────────────────────────────────────────────
    def set_books(self, books: list[BookInfo]) -> None:
        """Replace the list (favourites are shown first, order kept otherwise)."""
        self._books = sorted(books, key=lambda b: not b.favorite)
        self.btn_clear.setEnabled(bool(self._books))
        self._rebuild()

    def set_current(self, path: str) -> None:
        """Mark the open book."""
        self._current = path
        for row in range(self.list.count()):
            item = self.list.item(row)
            card = self.list.itemWidget(item)
            if isinstance(card, BookRow):
                card.set_selected(card.info.path == path)
                if card.info.path == path:
                    self.list.scrollToItem(item)

    def focus_search(self) -> None:
        """Ctrl+F."""
        self.search.setFocus()
        self.search.selectAll()

    def _rebuild(self) -> None:
        query = self.search.text().strip().lower()
        self.list.clear()
        shown = [b for b in self._books
                 if not query or query in b.title.lower() or query in b.author.lower()
                 or query in b.path.lower()]
        groups: dict[str, list[BookInfo]] = {}
        for info in shown:
            groups.setdefault("Favoris" if info.favorite else info.folder, []).append(info)
        for name, infos in groups.items():
            if len(groups) > 1 or name == "Favoris":
                header = QListWidgetItem()
                header.setFlags(Qt.NoItemFlags)
                widget = GroupHeader(name)
                header.setSizeHint(widget.sizeHint())
                self.list.addItem(header)
                self.list.setItemWidget(header, widget)
            for info in infos:
                item = QListWidgetItem()
                item.setData(Qt.UserRole, info.path)
                row = BookRow(info)
                row.set_selected(info.path == self._current)
                item.setSizeHint(QSize(0, BookRow.HEIGHT))
                self.list.addItem(item)
                self.list.setItemWidget(item, row)
        self.empty.setVisible(not shown)
        self.empty.setText("Aucun livre ne correspond à la recherche." if query and self._books
                           else "Aucun livre.\nAjoutez des fichiers ou glissez-les dans la fenêtre.")

    def _on_click(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.UserRole)
        if path:
            self.book_selected.emit(path)

    def _context_menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        path = item.data(Qt.UserRole) if item else ""
        menu = QMenu(self)
        for action, label in ACTIONS:
            if action is None:
                menu.addSeparator()
                continue
            entry = menu.addAction(label)
            entry.setEnabled(bool(path) or action == "clear")
            entry.triggered.connect(lambda _=False, a=action: self.action_requested.emit(a, path))
        menu.exec(self.list.mapToGlobal(pos))
