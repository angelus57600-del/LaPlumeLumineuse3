"""Luminous startup splash screen shown while the main window initializes."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QVBoxLayout, QWidget

from laplume import APP_NAME, APP_VERSION
from laplume.storage import paths
from laplume.ui import theme


class SplashScreen(QWidget):
    """Frameless rounded splash card with the luminous logo and loading progress."""

    WIDTH, HEIGHT = 400, 320

    def __init__(self) -> None:
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        theme.register_fonts()
        self.setFont(theme.ui_font())
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(self.WIDTH, self.HEIGHT)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 32, 32, 28)
        layout.setSpacing(10)

        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignCenter)
        if paths.LOGO_FILE.exists():
            src = QPixmap(str(paths.LOGO_FILE))
            if not src.isNull():
                pix = src.scaled(224, 224, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pix.setDevicePixelRatio(2)
                logo_label.setPixmap(pix)
        layout.addWidget(logo_label, 0, Qt.AlignHCenter)

        title = QLabel(APP_NAME)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            'color: #F3EEFF; font-family: "Source Serif 4", Georgia, serif; '
            "font-size: 24px; font-weight: 600; background: transparent;"
        )
        layout.addWidget(title)

        subtitle = QLabel(f"LIRE  ·  ÉCOUTER  ·  EXPORTER  ·  v{APP_VERSION.split('.')[0]}")
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setStyleSheet(
            "color: #B49BF7; font-size: 11px; font-weight: 600; "
            "letter-spacing: 1.4px; background: transparent;"
        )
        layout.addWidget(subtitle)

        layout.addStretch(1)

        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setValue(15)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(5)
        self._bar.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,0.09); border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            "stop:0 #9B7BF7, stop:1 #F5C97B); border-radius: 2px; }"
        )
        layout.addWidget(self._bar)

        self._status = QLabel("Démarrage…")
        self._status.setAlignment(Qt.AlignCenter)
        self._status.setStyleSheet("color: #A69FC6; font-size: 12px; background: transparent;")
        layout.addWidget(self._status)

        self._center_on_screen()

    def _center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.center() - self.rect().center())

    def set_progress(self, percent: int, message: str) -> None:
        """Update progress bar and label, processing paint events immediately."""
        self._bar.setValue(max(0, min(100, percent)))
        self._status.setText(message)
        QApplication.processEvents()

    def finish(self, window: QWidget) -> None:
        """Show 100%, reveal *window*, and fade out smoothly."""
        self.set_progress(100, "Prêt !")
        window.show()
        QTimer.singleShot(250, self._fade_out)

    def _fade_out(self) -> None:
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(220)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(self.close)
        anim.start(QPropertyAnimation.DeleteWhenStopped)
        self._fade_anim = anim

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(rect, 20, 20)
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, QColor("#1B1438"))
        grad.setColorAt(1.0, QColor("#0F0C1B"))
        painter.fillPath(path, grad)
        painter.setPen(QPen(QColor("#4A3B7A"), 1.5))
        painter.drawPath(path)
        painter.end()
