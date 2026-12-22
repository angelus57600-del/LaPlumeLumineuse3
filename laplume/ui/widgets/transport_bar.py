"""Bottom reading bar (64 px): transport, progress, speed, volume, export."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSlider, QWidget

from laplume.ui import theme

from .icon_button import IconButton, IconLabel

SPEED_OPTIONS: tuple[int, ...] = (100, 125, 135, 145, 150, 175, 200)


def nearest_speed(value: int) -> int:
    """Snap any saved speed (in hundredths) to the closest option in SPEED_OPTIONS."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 100
    return min(SPEED_OPTIONS, key=lambda opt: abs(opt - v))


def speed_label(value: int) -> str:
    """'1×' or '1,25×' from a speed value in hundredths."""
    if value % 100 == 0:
        return f"{value // 100}×"
    return f"{value / 100:.2f}×".replace(".", ",")


class TransportBar(QWidget):
    """Previous book · Start · Play/Pause · Stop · Next book · Emergency stop | progress | speed | volume."""

    previous_book = Signal()
    next_book = Signal()
    restart = Signal()
    play_pause = Signal()
    stop = Signal()
    emergency = Signal()
    seek = Signal(int)                 # percentage 0..1000 (per mille)
    speed_changed = Signal(int)        # hundredths: 25..400
    volume_changed = Signal(int)       # percent: 0..200
    export_requested = Signal()
    settings_toggled = Signal()

    HEIGHT = 64

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TransportBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(self.HEIGHT)
        s = theme.SPACE
        row = QHBoxLayout(self)
        row.setContentsMargins(s["l"], s["s"], s["l"], s["s"])
        row.setSpacing(s["s"])

        self.btn_prev = IconButton("skip-back", "Livre précédent (←)")
        self.btn_restart = IconButton("rotate-ccw", "Revenir au début (Ctrl+R)")
        self.btn_play = IconButton("play", "Lire (Espace)", color="accent_text", size=22, flat=False)
        self.btn_play.setObjectName("PlayButton")
        self.btn_stop = IconButton("square", "Arrêter (Échap)")
        self.btn_next = IconButton("skip-forward", "Livre suivant (→)")
        for btn, signal in ((self.btn_prev, self.previous_book), (self.btn_restart, self.restart),
                            (self.btn_play, self.play_pause), (self.btn_stop, self.stop),
                            (self.btn_next, self.next_book)):
            btn.clicked.connect(signal.emit)
            row.addWidget(btn)
        self.btn_emergency = IconButton("square", "Arrêt d'urgence : couper immédiatement toutes les voix (F12)",
                                        text="STOP", color="#FFFFFF", size=14, flat=False)
        self.btn_emergency.setObjectName("Emergency")
        self.btn_emergency.clicked.connect(self.emergency.emit)
        row.addWidget(self.btn_emergency)

        row.addSpacing(s["m"])
        self.progress = QSlider(Qt.Horizontal)
        self.progress.setRange(0, 1000)
        self.progress.setAccessibleName("Progression dans le livre")
        self.progress.setToolTip("Progression dans le livre : glissez pour vous déplacer")
        self.progress.sliderReleased.connect(lambda: self.seek.emit(self.progress.value()))
        self.progress_label = QLabel("0 %")
        self.progress_label.setObjectName("Muted")
        self.progress_label.setMinimumWidth(40)
        row.addWidget(self.progress, 3)
        row.addWidget(self.progress_label)

        row.addSpacing(s["m"])
        row.addWidget(IconLabel("gauge", "Vitesse de lecture"))
        self.speed = QComboBox()
        for opt in SPEED_OPTIONS:
            self.speed.addItem(speed_label(opt), opt)
        self.speed.setFixedWidth(84)
        self.speed.setAccessibleName("Vitesse")
        self.speed.setToolTip("Vitesse de lecture (1× à 2×)")
        self.speed.currentIndexChanged.connect(self._on_speed)
        row.addWidget(self.speed)

        row.addWidget(IconLabel("volume-2", "Volume"))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 200)
        self.volume.setFixedWidth(100)
        self.volume.setAccessibleName("Volume")
        self.volume_value = QLabel("95 %")
        self.volume_value.setMinimumWidth(44)
        self.volume.valueChanged.connect(self._on_volume)
        row.addWidget(self.volume)
        row.addWidget(self.volume_value)

        row.addSpacing(s["m"])
        self.btn_export = IconButton("download", "Exporter le livre en fichier audio",
                                     text="Exporter en audio", flat=False, size=18)
        self.btn_export.clicked.connect(self.export_requested.emit)
        row.addWidget(self.btn_export)
        self.btn_settings = IconButton("panel-right", "Afficher les réglages (Ctrl+,)", checkable=True)
        self.btn_settings.clicked.connect(self.settings_toggled.emit)
        row.addWidget(self.btn_settings)

    # ── Updates from the window ──────────────────────────────────────────────
    def set_playing(self, playing: bool) -> None:
        """Play ↔ pause icon."""
        self.btn_play.set_icon("pause" if playing else "play",
                               "Pause (Espace)" if playing else "Lire (Espace)")

    def set_progress(self, index: int, total: int) -> None:
        """Move the progress slider unless the user is dragging it."""
        per_mille = int(index / total * 1000) if total else 0
        if not self.progress.isSliderDown():
            self.progress.blockSignals(True)
            self.progress.setValue(per_mille)
            self.progress.blockSignals(False)
        self.progress_label.setText(f"{per_mille // 10} %")

    def set_speed(self, value: int, emit: bool = False) -> None:
        """Select the closest allowed speed value in the dropdown."""
        snapped = nearest_speed(value)
        idx = max(0, self.speed.findData(snapped))
        if not emit:
            self.speed.blockSignals(True)
        self.speed.setCurrentIndex(idx)
        if not emit:
            self.speed.blockSignals(False)

    def set_audio_values(self, speed: int, volume: int) -> None:
        """Initial values, without emitting change signals."""
        self.set_speed(speed, emit=False)
        self.volume.blockSignals(True)
        self.volume.setValue(volume)
        self.volume.blockSignals(False)
        self.volume_value.setText(f"{volume} %")

    def _on_speed(self, _index: int) -> None:
        value = int(self.speed.currentData() or 100)
        self.speed_changed.emit(value)

    def _on_volume(self, value: int) -> None:
        self.volume_value.setText(f"{value} %")
        self.volume_changed.emit(value)
