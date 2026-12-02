"""Résumé automatique of the open book."""
from __future__ import annotations

from PySide6.QtWidgets import QDialogButtonBox, QLabel, QWidget

from laplume.core.book import LoadedBook

from .base import Dialog

WORDS_PER_MINUTE = 150


class SummaryDialog(Dialog):
    """Opening of the book, chapters, characters and estimated listening time."""

    def __init__(self, parent: QWidget | None, book: LoadedBook, title: str) -> None:
        super().__init__(parent, "Résumé", title, width=560)
        analysis = book.analysis
        minutes = max(1, book.word_count // WORDS_PER_MINUTE)
        hours, mins = divmod(minutes, 60)
        duration = f"{hours} h {mins:02d}" if hours else f"{mins} min"
        facts = QLabel(f"{book.format_label} · {book.word_count:,} mots · environ {duration} d'écoute\n"
                       f"{len(analysis.chapters)} chapitre(s) · {len(analysis.characters)} personnage(s)"
                       .replace(",", " "))
        facts.setObjectName("Muted")
        self.body.addWidget(facts)
        text = QLabel(analysis.summary or "Aucun résumé disponible pour ce livre.")
        text.setWordWrap(True)
        self.body.addWidget(text)
        if analysis.chapters:
            chapters = QLabel("Chapitres : " + " · ".join(c.title for c in analysis.chapters[:12])
                              + (" …" if len(analysis.chapters) > 12 else ""))
            chapters.setObjectName("Muted")
            chapters.setWordWrap(True)
            self.body.addWidget(chapters)
        self.add_buttons(QDialogButtonBox.Close)
