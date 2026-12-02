"""One book in the library: a compact row (icon · title · progress)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from laplume.ui import theme


@dataclass
class BookInfo:
    """What a row displays."""

    path: str
    title: str
    author: str = ""
    format: str = ""
    percent: int = 0
    started: bool = False
    favorite: bool = False
    status: str = "ok"          # ok | unavailable | missing

    @property
    def folder(self) -> str:
        """Name of the folder holding the book (used to group rows)."""
        return Path(self.path).parent.name


def pretty_title(stem: str) -> str:
    """'01-Chapitre1' → 'Chapitre 1', '00-Prologue' → 'Prologue'."""
    text = re.sub(r"^\d+[\s._-]+", "", stem)
    text = re.sub(r"(?<=[A-Za-zÀ-ÿ])(?=\d)", " ", text).replace("_", " ").strip()
    return text or stem


class BookRow(QFrame):
    """Row widget placed inside the library list."""

    HEIGHT = 44

    def __init__(self, info: BookInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.info = info
        self.setObjectName("BookRow")
        self.setProperty("selected", False)
        self.setFixedHeight(self.HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.SPACE["s"], 0, theme.SPACE["s"], 0)
        row.setSpacing(theme.SPACE["s"])
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        row.addWidget(self.icon)
        self.title = QLabel(info.title)
        self.title.setMinimumWidth(0)
        row.addWidget(self.title, 1)
        if info.format:
            badge = QLabel(info.format.upper()[:4])
            badge.setObjectName("FormatBadge")
            row.addWidget(badge)
        self.state = QLabel(self._state_text())
        self.state.setObjectName("Muted")
        row.addWidget(self.state)
        self.setToolTip(self._tooltip())
        if info.status != "ok":
            self.title.setObjectName("Muted")
        theme.manager().changed.connect(self._refresh_icon)
        self._refresh_icon()

    def _state_text(self) -> str:
        if self.info.status != "ok":
            return "—"
        if self.info.percent >= 99:
            return "lu"
        return f"{self.info.percent} %" if self.info.started else ""

    def _tooltip(self) -> str:
        notes = {"unavailable": "\nIndisponible : lecteur débranché", "missing": "\nFichier introuvable"}
        return self.info.path + notes.get(self.info.status, "")

    def _refresh_icon(self) -> None:
        name, color = ("star", "warning") if self.info.favorite else ("file-text", "text_muted")
        self.icon.setPixmap(theme.manager().icon(name, color, 18).pixmap(18, 18))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        metrics = self.title.fontMetrics()
        self.title.setText(metrics.elidedText(self.info.title, Qt.ElideRight, max(20, self.title.width())))

    def set_selected(self, selected: bool) -> None:
        """Highlight the open book."""
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)


class GroupHeader(QWidget):
    """Folder name above a group of rows."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(theme.SPACE["xs"], theme.SPACE["s"], 0, theme.SPACE["xs"])
        row.setSpacing(theme.SPACE["s"])
        self.icon = QLabel()
        self.icon.setPixmap(theme.manager().icon("folder", "accent", 16).pixmap(16, 16))
        label = QLabel(name)
        label.setObjectName("GroupLabel")
        row.addWidget(self.icon)
        row.addWidget(label, 1)
