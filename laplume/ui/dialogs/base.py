"""Shared layout helpers for dialogs (consistent spacing and buttons)."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from laplume.tts.emergency import stop_everything
from laplume.ui import theme


class Dialog(QDialog):
    """Dialog with the standard margins, a title and a description."""

    PLAYS_VOICES = False         # True: an emergency stop button is added next to the others
    HELP_TOPIC = ""              # page of the help opened by the « Aide » button

    def __init__(self, parent: QWidget | None, title: str, description: str = "", width: int = 520) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(width)
        s = theme.SPACE
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(s["xl"], s["xl"], s["xl"], s["l"])
        self.body.setSpacing(s["m"])
        heading = QLabel(title)
        heading.setObjectName("PanelTitle")
        self.body.addWidget(heading)
        if description:
            text = QLabel(description)
            text.setObjectName("Muted")
            text.setWordWrap(True)
            self.body.addWidget(text)

    def add_buttons(self, buttons: QDialogButtonBox.StandardButton,
                    ok_text: str = "") -> QDialogButtonBox:
        """Add the bottom button row; the main button gets the accent style."""
        box = QDialogButtonBox(buttons)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        for kind in (QDialogButtonBox.Ok, QDialogButtonBox.Save):
            btn = box.button(kind)
            if btn:
                btn.setObjectName("Primary")
                if ok_text:
                    btn.setText(ok_text)
        for kind, text in ((QDialogButtonBox.Cancel, "Annuler"), (QDialogButtonBox.Close, "Fermer"),
                           (QDialogButtonBox.Save, ok_text or "Enregistrer")):
            btn = box.button(kind)
            if btn:
                btn.setText(text)
        if self.HELP_TOPIC:
            box.addButton("Aide", QDialogButtonBox.HelpRole).clicked.connect(self._open_help)
        if self.PLAYS_VOICES:
            stop = box.addButton("Arrêt d'urgence (F12)", QDialogButtonBox.ResetRole)
            stop.setObjectName("Emergency")
            stop.setAutoDefault(False)
            stop.setToolTip("Couper immédiatement toutes les voix")
            stop.clicked.connect(stop_everything)
        self.body.addWidget(box)
        return box

    def _open_help(self) -> None:
        from .help_dialog import HelpDialog
        HelpDialog(self, topic=self.HELP_TOPIC).exec()
