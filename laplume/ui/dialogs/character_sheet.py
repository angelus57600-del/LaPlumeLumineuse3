"""Fiche personnages: narrator voice + detected characters (gender, voice, test, merge, ignore)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
                               QWidget)

from laplume.core.segmentation import Segment
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.voice_test import VoiceTestWorker

from .base import Dialog
from .help_dialog import HelpDialog

AUTOMATIC = ""
GENDERS = [("homme", "M"), ("femme", "F"), ("inconnu", "")]


class CharacterSheetDialog(Dialog):
    """Narrator row + table: character · gender · lines · voice · test, plus Merge / Ignore."""

    def __init__(self, parent: QWidget | None, characters: dict[str, dict], catalog: VoiceCatalog,
                 choices: dict[str, str], language: str, book_name: str,
                 narrator_voice: str = "", genders: dict[str, str] | None = None,
                 merges: dict[str, str] | None = None, ignored: list[str] | None = None,
                 segments: list[Segment] | None = None,
                 custom_characters: dict[str, dict] | None = None) -> None:
        super().__init__(
            parent,
            "Fiche personnages",
            f"{book_name}\nChoisissez la voix du narrateur et de chaque personnage. "
            "« Automatique » utilise la voix homme ou femme par défaut selon le genre.",
            width=820,
        )
        self.catalog = catalog
        self.language = language
        self.segments = segments or []
        self._voices = catalog.ordered(language)
        self._choices = dict(choices or {})
        self._genders = dict(genders or {})
        self._merges = dict(merges or {})
        self._ignored = set(ignored or [])
        self._custom_chars = dict(custom_characters or {})
        self._raw_chars = {**dict(characters or {}), **self._custom_chars}
        self._tester: VoiceTestWorker | None = None

        # Narrator row at top
        narr_row = QHBoxLayout()
        narr_lbl = QLabel("Narrateur / Narratrice :")
        narr_lbl.setObjectName("CardTitle")
        self.narrator_combo = QComboBox()
        self.narrator_combo.addItem("Voix principale (réglages)", AUTOMATIC)
        for voice in self._voices:
            self.narrator_combo.addItem(voice["name"], voice["id"])
        self.narrator_combo.setCurrentIndex(max(0, self.narrator_combo.findData(narrator_voice)))
        narr_test = QPushButton("Tester")
        narr_test.clicked.connect(lambda: self._test_voice(
            self.narrator_combo.currentData() or "",
            "Le narrateur lit le récit avec calme et clarté.",
        ))
        narr_row.addWidget(narr_lbl)
        narr_row.addWidget(self.narrator_combo, 1)
        narr_row.addWidget(narr_test)
        self.body.addLayout(narr_row)

        self._combos: dict[str, QComboBox] = {}
        self._gender_combos: dict[str, QComboBox] = {}
        self._row_names: list[str] = []

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Personnage", "Genre", "Répliques", "Voix", "Test"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.body.addWidget(self.table)

        self.empty_label = QLabel("Aucun personnage détecté automatiquement. Vous pouvez en ajouter un ci-dessous.")
        self.empty_label.setObjectName("Muted")
        self.body.addWidget(self.empty_label)

        add_row = QHBoxLayout()
        self.add_name = QLineEdit()
        self.add_name.setPlaceholderText("Ajouter un personnage manuellement (ex. Personnage A)…")
        self.add_name.returnPressed.connect(self._add_manual)
        btn_add = QPushButton("Ajouter")
        btn_add.clicked.connect(self._add_manual)
        add_row.addWidget(self.add_name, 1)
        add_row.addWidget(btn_add)
        self.body.addLayout(add_row)

        actions = QHBoxLayout()
        btn_merge = QPushButton("Fusionner…")
        btn_merge.setToolTip("Regrouper le personnage sélectionné avec un autre nom")
        btn_merge.clicked.connect(self._merge_selected)
        btn_ignore = QPushButton("Ignorer")
        btn_ignore.setToolTip("Retirer ce nom (ce n'est pas un personnage)")
        btn_ignore.clicked.connect(self._ignore_selected)
        btn_help = QPushButton("Aide : détection & balises…")
        btn_help.clicked.connect(lambda: HelpDialog(self).exec())
        actions.addWidget(btn_merge)
        actions.addWidget(btn_ignore)
        actions.addStretch()
        actions.addWidget(btn_help)
        self.body.addLayout(actions)

        self._rebuild_table()
        self.add_buttons(QDialogButtonBox.Save | QDialogButtonBox.Cancel)

    def _effective_characters(self) -> list[tuple[str, dict]]:
        merged: dict[str, dict] = {}
        for name, info in self._raw_chars.items():
            target = self._merges.get(name, name)
            if target in self._ignored:
                continue
            entry = merged.setdefault(target, {"count": 0, "gender": info.get("gender", "")})
            entry["count"] += int(info.get("count", 0))
            if not entry["gender"] and info.get("gender"):
                entry["gender"] = info["gender"]
        return sorted(merged.items(), key=lambda kv: kv[1]["count"], reverse=True)

    def _rebuild_table(self) -> None:
        self._save_current_widgets()
        rows = self._effective_characters()
        self._combos.clear()
        self._gender_combos.clear()
        self._row_names = [name for name, _ in rows]
        self.table.setRowCount(len(rows))
        self.empty_label.setVisible(not rows)
        self.table.setMinimumHeight(min(380, 54 + 42 * max(1, len(rows))))

        for row, (name, info) in enumerate(rows):
            item_name = QTableWidgetItem(name)
            item_name.setFlags(item_name.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, item_name)

            g_combo = QComboBox()
            for label, code in GENDERS:
                g_combo.addItem(label, code)
            g_val = self._genders.get(name, info.get("gender", ""))
            g_combo.setCurrentIndex(max(0, g_combo.findData(g_val)))
            self.table.setCellWidget(row, 1, g_combo)
            self._gender_combos[name] = g_combo

            cnt = QTableWidgetItem(str(info["count"]))
            cnt.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, 2, cnt)

            v_combo = QComboBox()
            v_combo.addItem("Automatique", AUTOMATIC)
            for voice in self._voices:
                v_combo.addItem(voice["name"], voice["id"])
            v_combo.setCurrentIndex(max(0, v_combo.findData(self._choices.get(name, AUTOMATIC))))
            self.table.setCellWidget(row, 3, v_combo)
            self._combos[name] = v_combo

            btn_test = QPushButton("Tester")
            btn_test.clicked.connect(lambda _=False, n=name: self._test_character(n))
            self.table.setCellWidget(row, 4, btn_test)

    def _save_current_widgets(self) -> None:
        for name, combo in self._combos.items():
            val = combo.currentData() or ""
            if val:
                self._choices[name] = val
            else:
                self._choices.pop(name, None)
        for name, combo in self._gender_combos.items():
            self._genders[name] = combo.currentData() or ""

    def _selected_name(self) -> str:
        row = self.table.currentRow()
        if 0 <= row < len(self._row_names):
            return self._row_names[row]
        return ""

    def _add_manual(self) -> None:
        name = self.add_name.text().strip()
        if not name:
            return
        self.add_name.clear()
        self._ignored.discard(name)
        if name not in self._raw_chars:
            info = {"count": 0, "gender": ""}
            self._custom_chars[name] = info
            self._raw_chars[name] = info
        self._rebuild_table()

    def _merge_selected(self) -> None:
        src = self._selected_name()
        if not src or len(self._row_names) < 2:
            QMessageBox.information(self, "Fusionner", "Sélectionnez un personnage à fusionner avec un autre.")
            return
        others = [n for n in self._row_names if n != src]
        target, ok = QInputDialog.getItem(
            self, "Fusionner des personnages",
            f"« {src} » désigne la même personne que :", others, 0, False,
        )
        if not ok or not target:
            return
        self._merges[src] = target
        for k, v in list(self._merges.items()):
            if v == src:
                self._merges[k] = target
        self._rebuild_table()

    def _ignore_selected(self) -> None:
        name = self._selected_name()
        if not name:
            QMessageBox.information(self, "Ignorer", "Sélectionnez d'abord une ligne à ignorer.")
            return
        self._ignored.add(name)
        self._rebuild_table()

    def _sample_line(self, character: str) -> str:
        for seg in self.segments:
            sp = seg.meta.get("speaker") or seg.speaker
            if self._merges.get(sp, sp) == character and seg.text.strip():
                return seg.text[:220]
        return f"Bonjour, je suis {character}."

    def _test_character(self, character: str) -> None:
        self._save_current_widgets()
        vid = self._choices.get(character, "")
        if not vid:
            g = self._genders.get(character, "")
            main_win = self.parent()
            cfg = getattr(main_win, "config", None)
            if cfg and g == "M":
                vid = cfg.get("voice_male_id", "")
            elif cfg and g == "F":
                vid = cfg.get("voice_female_id", "")
        self._test_voice(vid, self._sample_line(character))

    def _test_voice(self, voice_id: str, text: str) -> None:
        voice = self.catalog.get(voice_id) or self.catalog.default_voice(self.language)
        if not voice or not self.catalog.is_usable(voice):
            QMessageBox.information(self, "Tester", "Cette voix n'est pas encore installée.")
            return
        if self._tester and self._tester.isRunning():
            self._tester.cancel()
            self._tester.wait(1000)
        cfg = getattr(self.parent(), "config", None)
        speed = int(cfg.get("speed", 100)) / 100 if cfg else 1.0
        volume = int(cfg.get("volume", 95)) / 100 if cfg else 0.95
        worker = VoiceTestWorker(voice, speed=speed, volume=volume, text=text)
        worker.failed.connect(lambda msg: QMessageBox.warning(self, "Test impossible", msg))
        self._tester = worker
        worker.start()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._tester and self._tester.isRunning():
            self._tester.cancel()
            self._tester.wait(1000)
        super().closeEvent(event)

    # ── Results ──────────────────────────────────────────────────────────────
    def narrator_voice(self) -> str:
        return self.narrator_combo.currentData() or ""

    def choices(self) -> dict[str, str]:
        self._save_current_widgets()
        return dict(self._choices)

    def genders(self) -> dict[str, str]:
        self._save_current_widgets()
        return dict(self._genders)

    def merges(self) -> dict[str, str]:
        return dict(self._merges)

    def ignored(self) -> list[str]:
        return sorted(self._ignored)

    def custom_characters(self) -> dict[str, dict]:
        return dict(self._custom_chars)
