"""Download free French Piper voices (progress through Qt signals only)."""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QDialogButtonBox, QGridLayout, QLabel, QProgressBar, QPushButton, QWidget

from laplume.tts.piper import PIPER_FR_CATALOG, download_model, model_location

from .base import Dialog


class DownloadWorker(QThread):
    """Download one voice in the background."""

    progress = Signal(int)
    done = Signal()
    failed = Signal(str)

    def __init__(self, key: str, folder: str) -> None:
        super().__init__()
        self.key, self.folder = key, folder
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            download_model(self.key, self.folder, self.progress.emit, self.cancel_event)
            self.done.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


class PiperDownloadDialog(Dialog):
    """List of catalogue voices with a download button each."""

    voices_changed = Signal()

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent, "Télécharger des voix Piper",
                         "Voix françaises gratuites, utilisables sans internet une fois téléchargées.")
        self._worker: DownloadWorker | None = None
        grid = QGridLayout()
        self._rows: dict[str, tuple[QProgressBar, QPushButton]] = {}
        for row, (name, key, folder, _gender) in enumerate(PIPER_FR_CATALOG):
            installed = model_location(key) is not None
            grid.addWidget(QLabel(name), row, 0)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(100 if installed else 0)
            bar.setFixedWidth(120)
            button = QPushButton("Installée" if installed else "Télécharger")
            button.setEnabled(not installed)
            button.clicked.connect(lambda _=False, k=key, f=folder: self._download(k, f))
            grid.addWidget(bar, row, 1)
            grid.addWidget(button, row, 2)
            self._rows[key] = (bar, button)
        self.body.addLayout(grid)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        self.body.addWidget(self.status)
        self.add_buttons(QDialogButtonBox.Close)

    def _download(self, key: str, folder: str) -> None:
        if self._worker and self._worker.isRunning():
            return
        bar, button = self._rows[key]
        button.setEnabled(False)
        self.status.setText(f"Téléchargement de {key}…")
        worker = DownloadWorker(key, folder)
        worker.progress.connect(bar.setValue)
        worker.done.connect(lambda: self._finished(key, ""))
        worker.failed.connect(lambda msg: self._finished(key, msg))
        self._worker = worker
        worker.start()

    def _finished(self, key: str, error: str) -> None:
        bar, button = self._rows[key]
        if error:
            self.status.setText(f"Échec : {error}")
            button.setEnabled(True)
            bar.setValue(0)
        else:
            self.status.setText("Voix installée.")
            button.setText("Installée")
            bar.setValue(100)
            self.voices_changed.emit()

    def done(self, result: int) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.cancel_event.set()
            self._worker.wait(3000)
        super().done(result)
