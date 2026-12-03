"""Fiche personnages: detected characters and their optional voice.

« Automatique » (default) keeps the normal rule; choosing a voice makes the
live AI reading use it for that character's lines. The cloned voice is
listed (marked « lente ») but only applies when chosen here explicitly.
"""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QWidget)

from laplume.tts.catalog import VoiceCatalog

from .base import Dialog
from .help_dialog import HelpDialog

AUTOMATIC = ""


class CharacterSheetDialog(Dialog):
    """Table: character · lines · dominant emotion · gender · voice."""

    def __init__(self, parent: QWidget | None, characters: dict[str, dict], catalog: VoiceCatalog,
                 choices: dict[str, str], language: str, book_name: str,
                 designs: dict[str, str] | None = None, can_design: bool = False) -> None:
        hint = (" Avec Qwen3-TTS, « Décrire la voix » crée une voix unique pour le personnage "
                "(ex. : voix grave d'un vieil homme, lente et rocailleuse).") if can_design else ""
        super().__init__(parent, "Fiche personnages",
                         f"{book_name}\nLa voix choisie ici est utilisée par la Lecture vivante IA. "
                         "« Automatique » : voix homme/femme ou voix principale." + hint,
                         width=900 if can_design else 720)
        self._combos: dict[str, QComboBox] = {}
        self._designs: dict[str, QLineEdit] = {}
        designs = designs or {}
        rows = sorted(characters.items(), key=lambda kv: kv[1]["count"], reverse=True)
        if not rows:
            empty = QLabel("Aucun personnage détecté dans ce livre.")
            empty.setObjectName("Muted")
            self.body.addWidget(empty)
        columns = ["Personnage", "Répliques", "Émotion dominante", "Genre", "Voix"]
        if can_design:
            columns.append("Décrire la voix")
        table = QTableWidget(len(rows), len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(len(columns) - 1, QHeaderView.Stretch)
        voices = catalog.ordered(language)
        genders = {"M": "homme", "F": "femme"}
        for row, (name, info) in enumerate(rows):
            emotions = info.get("emotions") or {}
            top = max(emotions, key=emotions.get) if emotions else "neutre"
            for col, value in enumerate((name, str(info["count"]), top, genders.get(info.get("gender"), "—"))):
                table.setItem(row, col, QTableWidgetItem(value))
            combo = QComboBox()
            combo.addItem("Automatique", AUTOMATIC)
            for voice in voices:
                slow = " (lente)" if voice.get("slow") else ""
                combo.addItem(f"{voice['name']}{slow}", voice["id"])
            combo.setCurrentIndex(max(0, combo.findData(choices.get(name, AUTOMATIC))))
            table.setCellWidget(row, 4, combo)
            self._combos[name] = combo
            if can_design:
                field = QLineEdit(designs.get(name, ""))
                field.setPlaceholderText("Décrire la voix…")
                table.setCellWidget(row, 5, field)
                self._designs[name] = field
        table.setMinimumHeight(min(420, 60 + 44 * max(1, len(rows))))
        self.body.addWidget(table)
        help_btn = QPushButton("Comment fonctionne la détection automatique ? (Aide + Prompt IA)")
        help_btn.clicked.connect(lambda: HelpDialog(self).exec())
        self.body.addWidget(help_btn)
        self.add_buttons(QDialogButtonBox.Save | QDialogButtonBox.Cancel)

    def designs(self) -> dict[str, str]:
        """{character: description} for characters with a described voice."""
        return {name: field.text().strip() for name, field in self._designs.items() if field.text().strip()}

    def choices(self) -> dict[str, str]:
        """{character: voice_id} for characters not on « Automatique »."""
        return {name: combo.currentData() for name, combo in self._combos.items() if combo.currentData()}
