"""Notes et favoris — fixes the v2 crash (QPlainTextEdit was not imported)."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QFormLayout, QLineEdit, QPlainTextEdit, QWidget

from .base import Dialog


class NotesFavoritesDialog(Dialog):
    """Edit title, author, favourite flag, favourite chapter and notes of a book."""

    def __init__(self, parent: QWidget | None, meta: dict, book_name: str) -> None:
        super().__init__(parent, "Notes et favoris", book_name)
        self.chk_favorite = QCheckBox("Livre favori (affiché en tête de la bibliothèque)")
        self.chk_favorite.setChecked(bool(meta.get("favorite")))
        self.body.addWidget(self.chk_favorite)
        form = QFormLayout()
        self.inp_title = QLineEdit(meta.get("title", ""))
        self.inp_author = QLineEdit(meta.get("author", ""))
        self.inp_chapter = QLineEdit(meta.get("favorite_chapter", ""))
        self.txt_notes = QPlainTextEdit(meta.get("notes", ""))
        self.txt_notes.setMinimumHeight(160)
        self.txt_notes.setPlaceholderText("Vos notes sur ce livre…")
        form.addRow("Titre", self.inp_title)
        form.addRow("Auteur", self.inp_author)
        form.addRow("Chapitre préféré", self.inp_chapter)
        form.addRow("Notes", self.txt_notes)
        self.body.addLayout(form)
        self.add_buttons(QDialogButtonBox.Save | QDialogButtonBox.Cancel)

    def values(self) -> dict:
        """Fields to merge into the book metadata."""
        return {"favorite": self.chk_favorite.isChecked(), "title": self.inp_title.text().strip(),
                "author": self.inp_author.text().strip(),
                "favorite_chapter": self.inp_chapter.text().strip(),
                "notes": self.txt_notes.toPlainText().strip()}
