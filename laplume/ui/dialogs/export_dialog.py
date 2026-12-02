"""Export options and progress dialogs."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QLabel, QProgressBar, QWidget

from .base import Dialog


class ExportOptionsDialog(Dialog):
    """Format, scope and subtitles."""

    def __init__(self, parent: QWidget | None, voice_name: str, has_chapters: bool) -> None:
        super().__init__(parent, "Exporter en audio", f"Voix utilisée : {voice_name}")
        form = QFormLayout()
        self.combo_format = QComboBox()
        self.combo_format.addItem("WAV (sans perte)", "wav")
        self.combo_format.addItem("MP3 (plus léger, nécessite ffmpeg)", "mp3")
        self.combo_scope = QComboBox()
        self.combo_scope.addItem("Un seul fichier", False)
        if has_chapters:
            self.combo_scope.addItem("Un fichier par chapitre", True)
        self.chk_srt = QCheckBox("Créer aussi les sous-titres (.srt)")
        form.addRow("Format", self.combo_format)
        form.addRow("Découpage", self.combo_scope)
        form.addRow("", self.chk_srt)
        self.body.addLayout(form)
        self.add_buttons(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, "Choisir l'emplacement…")

    @property
    def output_format(self) -> str:
        """'wav' or 'mp3'."""
        return self.combo_format.currentData()

    @property
    def per_chapter(self) -> bool:
        """One file per chapter."""
        return bool(self.combo_scope.currentData())


class ExportProgressDialog(Dialog):
    """Progress bar with a cancel button."""

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent, "Export audio en cours", "Vous pouvez annuler à tout moment.")
        self.bar = QProgressBar()
        self.bar.setObjectName("Big")
        self.body.addWidget(self.bar)
        self.label = QLabel("Préparation…")
        self.label.setObjectName("Muted")
        self.body.addWidget(self.label)
        self.add_buttons(QDialogButtonBox.Cancel)

    def update_progress(self, current: int, total: int) -> None:
        """Segment counter."""
        self.bar.setRange(0, total)
        self.bar.setValue(current)
        self.label.setText(f"Passage {current} sur {total} ({int(current / total * 100)} %)")
