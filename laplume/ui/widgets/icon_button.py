"""Icon-only (or icon + text) button that follows the theme colours."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QToolButton, QWidget

from laplume.ui import theme


class IconButton(QToolButton):
    """Button showing a Lucide icon; icon-only buttons always get a tooltip."""

    def __init__(self, icon: str, tooltip: str, parent: QWidget | None = None, *, text: str = "",
                 color: str = "text", size: int = 20, flat: bool = True, checkable: bool = False) -> None:
        super().__init__(parent)
        self._icon_name, self._color, self._size = icon, color, size
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setIconSize(QSize(size, size))
        if text:
            self.setText(text)
            self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            self.setStyleSheet(f"padding: 0 {theme.SPACE['m']}px;")
        if flat:
            self.setObjectName("Flat")
        theme.manager().changed.connect(self._refresh)
        self._refresh()

    def set_icon(self, icon: str, tooltip: str | None = None) -> None:
        """Swap the icon (e.g. play ↔ pause)."""
        self._icon_name = icon
        if tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleName(tooltip)
        self._refresh()

    def set_color(self, color: str) -> None:
        """Change the icon colour token."""
        self._color = color
        self._refresh()

    def _refresh(self) -> None:
        self.setIcon(theme.manager().icon(self._icon_name, self._color, self._size))


class IconLabel(QLabel):
    """Decorative icon (not clickable), recoloured with the theme."""

    def __init__(self, icon: str, tooltip: str = "", color: str = "text_muted", size: int = 18,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name, self._color, self._size = icon, color, size
        self.setToolTip(tooltip)
        self.setFixedSize(size + 4, size + 4)
        self.setAlignment(Qt.AlignCenter)
        theme.manager().changed.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        self.setPixmap(theme.manager().icon(self._icon_name, self._color, self._size).pixmap(self._size, self._size))
