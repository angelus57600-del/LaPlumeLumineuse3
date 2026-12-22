"""Guided tour: dims the window, lights up one area at a time and explains it."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from laplume.ui import theme

Step = tuple[QWidget, str, str]          # area to show, title, explanation


class GuidedTour(QWidget):
    """Overlay covering *window*; steps whose area is hidden are skipped."""

    def __init__(self, window: QWidget, steps: list[Step]) -> None:
        super().__init__(window)
        self.steps = [step for step in steps if step[0].isVisible()]
        self.index = 0
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.StrongFocus)
        self.bubble = QFrame(self)
        self.bubble.setObjectName("Card")
        self.bubble.setFixedWidth(360)
        s = theme.SPACE
        layout = QVBoxLayout(self.bubble)
        layout.setContentsMargins(s["l"], s["l"], s["l"], s["l"])
        layout.setSpacing(s["s"])
        self.title, self.text, self.count = QLabel(), QLabel(), QLabel()
        self.title.setObjectName("CardTitle")
        self.text.setWordWrap(True)
        self.count.setObjectName("Muted")
        layout.addWidget(self.title)
        layout.addWidget(self.text)
        row = QHBoxLayout()
        self.btn_quit, self.btn_back, self.btn_next = (QPushButton(t) for t in ("Quitter", "Retour", "Suivant"))
        self.btn_next.setObjectName("Primary")
        self.btn_quit.clicked.connect(self.close)
        self.btn_back.clicked.connect(lambda: self.go(-1))
        self.btn_next.clicked.connect(lambda: self.go(1))
        row.addWidget(self.count, 1)
        for button in (self.btn_quit, self.btn_back, self.btn_next):
            row.addWidget(button)
        layout.addLayout(row)
        window.installEventFilter(self)
        self.setGeometry(window.rect())
        if self.steps:
            self.show()
            self.raise_()
            self.go(0)
            self.btn_next.setFocus()

    def go(self, delta: int) -> None:
        """Next (+1) or previous (-1) step; closes after the last one."""
        self.index = max(0, self.index + delta)
        if self.index >= len(self.steps):
            self.close()
            return
        _area, title, text = self.steps[self.index]
        self.title.setText(title)
        self.text.setText(text)
        self.count.setText(f"{self.index + 1} / {len(self.steps)}")
        self.btn_back.setEnabled(self.index > 0)
        self.btn_next.setText("Terminer" if self.index == len(self.steps) - 1 else "Suivant")
        self._place()

    def _target(self) -> QRect:
        area = self.steps[self.index][0]
        origin = area.mapTo(self.parentWidget(), QPoint(0, 0))
        return QRect(origin, area.size()).adjusted(-4, -4, 4, 4).intersected(self.rect())

    def _place(self) -> None:
        """Bubble beside the area, on the side with room; over it when it fills the window."""
        self.bubble.setFixedHeight(self.bubble.layout().heightForWidth(self.bubble.width()))
        target, size, gap = self._target(), self.bubble.size(), 12
        centre = target.center()
        x, y = centre.x() - size.width() // 2, centre.y() - size.height() // 2
        if target.bottom() + gap + size.height() < self.height():
            y = target.bottom() + gap
        elif target.top() - gap - size.height() > 0:
            y = target.top() - gap - size.height()
        elif target.right() + gap + size.width() < self.width():
            x = target.right() + gap
        elif target.left() - gap - size.width() > 0:
            x = target.left() - gap - size.width()
        self.bubble.move(max(gap, min(x, self.width() - size.width() - gap)),
                         max(gap, min(y, self.height() - size.height() - gap)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        shade, hole = QPainterPath(), QPainterPath()
        shade.addRect(self.rect())
        if self.index < len(self.steps):
            hole.addRoundedRect(self._target(), 10, 10)
        painter.fillPath(shade.subtracted(hole), QColor(0, 0, 0, 165))
        painter.setPen(QPen(QColor(theme.manager().token("accent")), 2))
        painter.drawPath(hole)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.key() == Qt.Key_Right:
            self.go(1)
        elif event.key() == Qt.Key_Left:
            self.go(-1)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.parentWidget() and event.type() == QEvent.Resize and self.index < len(self.steps):
            self.setGeometry(obj.rect())
            self._place()
        return False
