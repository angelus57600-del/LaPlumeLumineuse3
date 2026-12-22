"""Book actions from the library's right-click menu, and audio export."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from laplume.core.book import LoadedBook, load_book
from laplume.export.audio_export import AudioExportWorker, build_jobs
from laplume.ui.dialogs.character_sheet import CharacterSheetDialog
from laplume.ui.dialogs.export_dialog import ExportOptionsDialog, ExportProgressDialog
from laplume.ui.dialogs.notes_favorites import NotesFavoritesDialog
from laplume.ui.dialogs.summary import SummaryDialog

if TYPE_CHECKING:
    from laplume.ui.main_window import MainWindow


class BookActions:
    """Opens the per-book dialogs on behalf of the main window."""

    def __init__(self, window: "MainWindow") -> None:
        self.window = window
        self._export_worker: AudioExportWorker | None = None

    def handle(self, action: str, path: str) -> None:
        """Dispatch a right-click menu action."""
        handlers = {"notes": self.notes, "characters": self.characters, "summary": self.summary,
                    "remove": self.remove, "clear": self.clear}
        handler = handlers.get(action)
        if handler:
            handler(path)

    def _title(self, path: str) -> str:
        return self.window.config.book_meta(path).get("title") or Path(path).stem

    def _book(self, path: str) -> LoadedBook | None:
        """The open book, or load it for the dialog (with a wait cursor)."""
        if self.window.book and self.window.book.path == path:
            return self.window.book
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            return load_book(path)
        except Exception as exc:
            QMessageBox.warning(self.window, "Livre illisible", f"Impossible d'ouvrir ce livre :\n{exc}")
            return None
        finally:
            QApplication.restoreOverrideCursor()

    # ── Dialogs ──────────────────────────────────────────────────────────────
    def notes(self, path: str) -> None:
        """Notes et favoris."""
        meta = self.window.config.book_meta(path)
        dialog = NotesFavoritesDialog(self.window, meta, Path(path).name)
        if dialog.exec():
            meta.update(dialog.values())
            self.window.config.save()
            self.window.library.notify()
            if self.window.book and self.window.book.path == path:
                self.window.reader.title.setText(meta.get("title") or Path(path).stem)

    def characters(self, path: str) -> None:
        """Fiche personnages with narrator + per-character voices, merges & ignores."""
        book = self._book(path)
        if not book:
            return
        meta = self.window.config.book_meta(path)
        dialog = CharacterSheetDialog(
            self.window,
            book.analysis.characters,
            self.window.catalog,
            meta.get("character_voices", {}),
            self.window.config.get("ui_language", "fr"),
            self._title(path),
            narrator_voice=meta.get("narrator_voice", ""),
            genders=meta.get("character_genders", {}),
            merges=meta.get("character_merges", {}),
            ignored=meta.get("character_ignored", []),
            segments=book.segments,
            custom_characters=meta.get("custom_characters", {}),
            narrator_fx=meta.get("narrator_fx", {}),
            character_fx=meta.get("character_fx", {}),
        )
        if dialog.exec():
            meta["narrator_voice"] = dialog.narrator_voice()
            meta["character_voices"] = dialog.choices()
            meta["character_genders"] = dialog.genders()
            meta["character_merges"] = dialog.merges()
            meta["character_ignored"] = dialog.ignored()
            meta["custom_characters"] = dialog.custom_characters()
            meta["narrator_fx"] = dialog.narrator_fx()
            meta["character_fx"] = dialog.character_fx()
            self.window.config.set("harmonize", dialog.harmonize())
            self.window.settings_panel.set_values(self.window.config)
            self.window.reading.settings_changed(immediate=True, new_voice=True)

    def summary(self, path: str) -> None:
        """Résumé automatique."""
        book = self._book(path)
        if book:
            SummaryDialog(self.window, book, self._title(path)).exec()

    def _clear_reader(self) -> None:
        """Stop reading and return the reading pane to the welcome screen."""
        self.window.reading.set_book(None)
        self.window.book = None
        self.window.transport.set_progress(0, 1)
        self.window.reader.show_message(
            "Ouvrez un livre depuis la bibliothèque,\nou glissez un fichier (EPUB, PDF, DOCX, TXT) dans la fenêtre."
        )
        self.window._set_status("")

    def remove(self, path: str) -> None:
        """Retirer de la liste."""
        if self.window.book and self.window.book.path == path:
            self._clear_reader()
        self.window.library.remove(path)

    def clear(self, _path: str = "") -> None:
        """Vider la liste, after confirmation."""
        answer = QMessageBox.question(self.window, "Vider la liste",
                                      "Retirer tous les livres de la bibliothèque ?\n"
                                      "Les fichiers ne sont pas supprimés et les positions de lecture sont gardées.")
        if answer == QMessageBox.Yes:
            self._clear_reader()
            self.window.library.clear()

    # ── Export ───────────────────────────────────────────────────────────────
    def export_audio(self) -> None:
        """Exporter en audio: options → file name → progress (cancellable)."""
        window = self.window
        book = window.book
        if not book or not book.segments:
            QMessageBox.information(window, "Exporter en audio", "Ouvrez d'abord un livre.")
            return
        resolver = window.reading.resolver()
        voice = resolver.main_voice()
        if not voice or not window.catalog.is_usable(voice):
            QMessageBox.warning(window, "Exporter en audio",
                                "La voix principale n'est pas utilisable. Choisissez une autre voix.")
            return
        options = ExportOptionsDialog(window, voice["name"], bool(book.analysis.chapters))
        if not options.exec():
            return
        ext = "." + options.output_format
        default = str(Path(book.path).with_suffix(ext).name)
        target, _ = QFileDialog.getSaveFileName(window, "Enregistrer l'audio", default,
                                                f"Audio (*{ext})")
        if not target:
            return
        window.reading.stop()
        jobs = build_jobs(Path(target).with_suffix(ext), book.segments, book.analysis.chapters,
                          options.per_chapter)
        worker = AudioExportWorker(jobs, resolver, window.reading.params(), options.output_format,
                                   options.chk_srt.isChecked())
        progress = ExportProgressDialog(window)
        worker.progress.connect(progress.update_progress)
        worker.status.connect(progress.label.setText)
        worker.done.connect(lambda path: self._export_done(progress, path))
        worker.failed.connect(lambda msg: self._export_failed(progress, msg))
        progress.rejected.connect(worker.cancel)
        self._export_worker = worker
        worker.start()
        progress.exec()
        worker.wait(5000)

    def _export_done(self, dialog: ExportProgressDialog, path: str) -> None:
        dialog.accept()
        QMessageBox.information(self.window, "Export terminé", f"Audio enregistré :\n{path}")

    def _export_failed(self, dialog: ExportProgressDialog, message: str) -> None:
        dialog.accept()
        QMessageBox.critical(self.window, "Export impossible", message)
