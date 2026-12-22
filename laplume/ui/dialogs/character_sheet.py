"""Fiche personnages: narrator voice + detected characters (gender, voice, test, merge, ignore)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialogButtonBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QSlider, QTableWidget,
                               QTableWidgetItem, QWidget)

from laplume.core.segmentation import Segment
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.emergency import stop_everything
from laplume.tts.voice_fx import CUSTOM_PRESET_LABEL, VOICE_PRESETS, VOLUME_RANGE, VoiceTransform, combine_fx
from laplume.tts.voice_test import VoiceTestWorker, retire
from laplume.ui.widgets.voice_fx_editor import VoiceFxEditor

from .base import Dialog
from .help_dialog import HelpDialog

AUTOMATIC = ""
NARRATOR_TARGET = "__narrator__"
GENDERS = [("homme", "M"), ("femme", "F"), ("ado / jeune", "A"), ("enfant", "E"), ("inconnu", "")]


def _preset_name(fx: VoiceTransform | dict | None) -> str:
    """Name of the effect, whatever the volume."""
    return VoiceTransform.from_dict({**VoiceTransform.from_dict(fx).to_dict(), "volume_pct": 100}).preset_name()


class VolumeControl(QWidget):
    """Volume slider of one voice, with its value."""

    def __init__(self, value: int, on_change) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 0, 8, 0)
        row.setSpacing(6)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(*VOLUME_RANGE)
        self.slider.setFixedWidth(110)
        self.slider.setAccessibleName("Volume de la voix")
        self.slider.setToolTip(f"Volume de cette voix ({VOLUME_RANGE[0]} % à {VOLUME_RANGE[1]} %)")
        self.label = QLabel()
        self.label.setFixedWidth(46)
        self.label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.slider)
        row.addWidget(self.label)
        self.set_value(value)
        self.slider.valueChanged.connect(lambda v: (self.label.setText(f"{v} %"), on_change(v)))

    def set_value(self, value: int) -> None:
        """Show *value* without reporting a change."""
        self.slider.blockSignals(True)
        self.slider.setValue(int(value))
        self.slider.blockSignals(False)
        self.label.setText(f"{self.slider.value()} %")


class CharacterSheetDialog(Dialog):
    """Narrator row + table: character · gender · lines · voice · test, plus Merge / Ignore."""

    PLAYS_VOICES = True

    def __init__(self, parent: QWidget | None, characters: dict[str, dict], catalog: VoiceCatalog,
                 choices: dict[str, str], language: str, book_name: str,
                 narrator_voice: str = "", genders: dict[str, str] | None = None,
                 merges: dict[str, str] | None = None, ignored: list[str] | None = None,
                 segments: list[Segment] | None = None,
                 custom_characters: dict[str, dict] | None = None,
                 narrator_fx: dict | None = None,
                 character_fx: dict[str, dict] | None = None) -> None:
        super().__init__(
            parent,
            "Fiche personnages",
            f"{book_name}\nChoisissez la voix et les effets du narrateur et de chaque personnage. "
            "« Automatique » attribue une voix distincte selon le genre.",
            width=1040,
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
        self._narrator_fx = VoiceTransform.from_dict(narrator_fx).to_dict()
        self._character_fx = {k: VoiceTransform.from_dict(v).to_dict() for k, v in (character_fx or {}).items()}
        self._fx_target: str = NARRATOR_TARGET
        self._tested = ""                       # who is being tested
        self._tester: VoiceTestWorker | None = None
        self._fx_debounce = QTimer(self)
        self._fx_debounce.setSingleShot(True)
        self._fx_debounce.setInterval(150)
        self._fx_debounce.timeout.connect(lambda: self._tester and self._tester.isRunning() and self._tester.notify_fx_changed())

        # Narrator row at top
        narr_row = QHBoxLayout()
        narr_lbl = QLabel("Narrateur / Narratrice :")
        narr_lbl.setObjectName("CardTitle")
        self.narrator_combo = QComboBox()
        self.narrator_combo.addItem("Voix principale (réglages)", AUTOMATIC)
        for voice in self._voices:
            self.narrator_combo.addItem(voice["name"], voice["id"])
        self.narrator_combo.setCurrentIndex(max(0, self.narrator_combo.findData(narrator_voice)))
        self.narrator_combo.currentIndexChanged.connect(lambda _: self._on_voice_changed(NARRATOR_TARGET))
        self.narr_fx_combo = self._make_preset_combo(self._narrator_fx)
        self.narr_fx_combo.currentIndexChanged.connect(lambda _: self._on_inline_preset(NARRATOR_TARGET, self.narr_fx_combo))
        self.btn_narr_fx = QPushButton("Curseurs")
        self.btn_narr_fx.setToolTip("Affiner la hauteur, le timbre et la vitesse du Narrateur")
        self.btn_narr_fx.clicked.connect(lambda: self._select_fx_target(NARRATOR_TARGET))
        narr_test = QPushButton("Tester")
        narr_test.clicked.connect(self._test_narrator)
        narr_row.addWidget(narr_lbl)
        narr_row.addWidget(self.narrator_combo, 1)
        self.narr_volume = VolumeControl(self._volume_of(NARRATOR_TARGET),
                                         lambda v: self._on_volume(NARRATOR_TARGET, v))
        narr_row.addWidget(QLabel("Volume"))
        narr_row.addWidget(self.narr_volume)
        narr_row.addWidget(self.narr_fx_combo)
        narr_row.addWidget(self.btn_narr_fx)
        narr_row.addWidget(narr_test)
        self.body.addLayout(narr_row)

        level_row = QHBoxLayout()
        self.chk_harmonize = QCheckBox("Harmoniser les volumes")
        self.chk_harmonize.setToolTip("Chaque voix est mesurée puis ramenée au même niveau : les voix faibles sont "
                                      "remontées, les voix trop fortes sont baissées.")
        self.chk_harmonize.setChecked(self._harmonize())
        self.chk_harmonize.toggled.connect(self._on_harmonize)
        level_hint = QLabel("Toutes les voix au même niveau. Les curseurs servent ensuite à nuancer.")
        level_hint.setObjectName("Muted")
        btn_level = QPushButton("Tous à 100 %")
        btn_level.setToolTip("Remettre le curseur de volume du narrateur et de chaque personnage à 100 %")
        btn_level.clicked.connect(self._reset_volumes)
        level_row.addWidget(self.chk_harmonize)
        level_row.addWidget(level_hint, 1)
        level_row.addWidget(btn_level)
        self.body.addLayout(level_row)

        self._combos: dict[str, QComboBox] = {}
        self._gender_combos: dict[str, QComboBox] = {}
        self._fx_combos: dict[str, QComboBox] = {}
        self._volumes: dict[str, VolumeControl] = {}
        self._row_names: list[str] = []

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Personnage", "Genre", "Répliques", "Voix", "Volume", "Effet", "Test"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(self._on_row_selected)
        self.body.addWidget(self.table)

        # Voice modification panel for Narrateur or the selected character
        fx_header = QHBoxLayout()
        self.fx_target_label = QLabel("Modification de voix : Narrateur / Narratrice")
        self.fx_target_label.setObjectName("CardTitle")
        self.btn_fx_test = QPushButton("Tester la voix")
        self.btn_fx_test.clicked.connect(self._test_current_fx_target)
        fx_header.addWidget(self.fx_target_label, 1)
        fx_header.addWidget(self.btn_fx_test)
        self.body.addLayout(fx_header)

        self.fx_editor = VoiceFxEditor(compact=True, two_columns=True)
        self.fx_editor.set_value(self._narrator_fx, emit=False)
        self.fx_editor.changed.connect(self._on_fx_changed)
        self.fx_editor.profile_applied.connect(self._on_profile_applied)
        self.fx_editor.save_profile_requested.connect(self._on_save_profile)
        self.fx_editor.rename_profile_requested.connect(self._on_rename_profile)
        self.fx_editor.delete_profile_requested.connect(self._on_delete_profile)
        cfg = getattr(parent, "config", None)
        if cfg and hasattr(cfg, "voice_profiles"):
            self.fx_editor.set_profiles(cfg.voice_profiles())
        self.body.addWidget(self.fx_editor)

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
        btn_help = QPushButton("Aide : détection && balises…")
        btn_help.clicked.connect(lambda: HelpDialog(self, topic="personnages").exec())
        btn_studio = QPushButton("Studio Vocal…")
        btn_studio.setObjectName("Primary")
        btn_studio.setToolTip("Ouvrir le Studio Vocal pour créer ou modifier une voix avec tous les effets")
        btn_studio.clicked.connect(self._open_studio)
        actions.addWidget(btn_merge)
        actions.addWidget(btn_ignore)
        actions.addWidget(btn_studio)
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
        self._fx_combos.clear()
        self._volumes.clear()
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
            v_combo.currentIndexChanged.connect(lambda _=0, n=name: self._on_voice_changed(n))
            self.table.setCellWidget(row, 3, v_combo)
            self._combos[name] = v_combo

            volume = VolumeControl(self._volume_of(name), lambda v, n=name: self._on_volume(n, v))
            self.table.setCellWidget(row, 4, volume)
            self._volumes[name] = volume

            fx_combo = self._make_preset_combo(self._character_fx.get(name))
            fx_combo.currentIndexChanged.connect(lambda _=0, n=name, c=fx_combo: self._on_inline_preset(n, c))
            self.table.setCellWidget(row, 5, fx_combo)
            self._fx_combos[name] = fx_combo

            btn_test = QPushButton("Tester")
            btn_test.clicked.connect(lambda _=False, n=name: self._test_character(n))
            self.table.setCellWidget(row, 6, btn_test)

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

    @staticmethod
    def _make_preset_combo(fx: dict | None) -> QComboBox:
        combo = QComboBox()
        for name, *_ in VOICE_PRESETS:
            combo.addItem(name, name)
        combo.addItem(CUSTOM_PRESET_LABEL, CUSTOM_PRESET_LABEL)
        preset = _preset_name(fx)
        combo.setCurrentIndex(max(0, combo.findData(preset)))
        return combo

    def _on_inline_preset(self, target: str, combo: QComboBox) -> None:
        preset = combo.currentData()
        if not preset or preset == CUSTOM_PRESET_LABEL:
            return
        tr = VoiceTransform.from_preset(preset)
        tr.volume_pct = self._volume_of(target)       # an effect does not change the chosen volume
        self._fx_target = target
        if target == NARRATOR_TARGET:
            self._narrator_fx = tr.to_dict()
            self.fx_target_label.setText("Modification de voix : Narrateur / Narratrice")
        else:
            if tr.is_neutral():
                self._character_fx.pop(target, None)
            else:
                self._character_fx[target] = tr.to_dict()
            self.fx_target_label.setText(f"Modification de voix : {target}")
        self.fx_editor.set_value(tr, emit=False)
        if self._tester and self._tester.isRunning():
            self._fx_debounce.start()

    def _on_row_selected(self, row: int, _col: int, _prev_row: int, _prev_col: int) -> None:
        if 0 <= row < len(self._row_names):
            self._select_fx_target(self._row_names[row])

    def _select_fx_target(self, target: str) -> None:
        self._fx_target = target
        if target == NARRATOR_TARGET:
            self.fx_target_label.setText("Modification de voix : Narrateur / Narratrice")
            self.fx_editor.set_value(self._narrator_fx, emit=False)
        else:
            self.fx_target_label.setText(f"Modification de voix : {target}")
            self.fx_editor.set_value(self._character_fx.get(target), emit=False)

    def _on_fx_changed(self, fx: dict) -> None:
        tr = VoiceTransform.from_dict(fx)
        preset = _preset_name(tr)
        self._sync_volume(self._fx_target, tr.volume_pct)
        if self._fx_target == NARRATOR_TARGET:
            self._narrator_fx = tr.to_dict()
            self._sync_combo(self.narr_fx_combo, preset)
        else:
            if tr.is_neutral():
                self._character_fx.pop(self._fx_target, None)
            else:
                self._character_fx[self._fx_target] = tr.to_dict()
            combo = self._fx_combos.get(self._fx_target)
            if combo:
                self._sync_combo(combo, preset)
        if self._tester and self._tester.isRunning():
            self._fx_debounce.start()

    # ── Volume of each voice ─────────────────────────────────────────────────
    def _fx_of(self, target: str) -> VoiceTransform:
        return VoiceTransform.from_dict(self._narrator_fx if target == NARRATOR_TARGET
                                        else self._character_fx.get(target))

    def _volume_of(self, target: str) -> int:
        return self._fx_of(target).volume_pct

    def _sync_volume(self, target: str, value: int) -> None:
        control = self.narr_volume if target == NARRATOR_TARGET else self._volumes.get(target)
        if control:
            control.set_value(value)

    def _on_volume(self, target: str, value: int) -> None:
        """Slider next to a voice: also selects that voice in the panel below."""
        fx = self._fx_of(target)
        fx.volume_pct = value
        self._select_fx_target(target)
        self.fx_editor.set_value(fx, emit=True)

    def _harmonize(self) -> bool:
        cfg = self._cfg()
        return bool(cfg.get("harmonize", True)) if cfg else True

    def _on_harmonize(self, _on: bool) -> None:
        if self._tester:
            self._tester.harmonize = self.chk_harmonize.isChecked()
            self._tester.notify_fx_changed()

    def _reset_volumes(self) -> None:
        for target in (NARRATOR_TARGET, *self._row_names):
            if self._volume_of(target) == 100:
                continue
            fx = self._fx_of(target)
            fx.volume_pct = 100
            if target == NARRATOR_TARGET:
                self._narrator_fx = fx.to_dict()
            elif fx.is_neutral():
                self._character_fx.pop(target, None)
            else:
                self._character_fx[target] = fx.to_dict()
            self._sync_volume(target, 100)
        self._select_fx_target(self._fx_target)
        if self._tester:
            self._tester.notify_fx_changed()

    def _narrator_provider(self) -> tuple[dict, str]:
        return self._narrator_fx, getattr(self._cfg(), "get", lambda *_: "off")("humanize", "off")

    @staticmethod
    def _sync_combo(combo: QComboBox, preset: str) -> None:
        idx = combo.findData(preset)
        if idx >= 0 and combo.currentIndex() != idx:
            combo.blockSignals(True)
            combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    def _cfg(self):
        return getattr(self.parent(), "config", None)

    def _on_profile_applied(self, profile: dict) -> None:
        base_vid = profile.get("base_voice_id", "")
        if base_vid:
            if self._fx_target == NARRATOR_TARGET:
                idx = self.narrator_combo.findData(base_vid)
                if idx >= 0:
                    self.narrator_combo.setCurrentIndex(idx)
            elif self._fx_target in self._combos:
                combo = self._combos[self._fx_target]
                idx = combo.findData(base_vid)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                    self._choices[self._fx_target] = base_vid
        self._on_fx_changed(profile.get("voice_fx") or {})

    def _on_save_profile(self, name: str) -> None:
        import re
        cfg = self._cfg()
        if not cfg or not hasattr(cfg, "save_voice_profile"):
            return
        self._save_current_widgets()
        slug = re.sub(r"[^\w\-]+", "_", name.lower()).strip("_") or "profil"
        pid = f"PROFILE::{slug}"
        if self._fx_target == NARRATOR_TARGET:
            base_vid = self.narrator_combo.currentData() or cfg.get("selected_voice", "")
        else:
            base_vid = self._choices.get(self._fx_target, "")
        profile = {
            "id": pid,
            "name": name,
            "base_voice_id": base_vid,
            "voice_fx": dict(self.fx_editor.value()),
            "humanize": cfg.get("humanize", "naturel"),
        }
        cfg.save_voice_profile(profile)
        self.fx_editor.set_profiles(cfg.voice_profiles(), pid)
        if hasattr(self.parent(), "settings_panel"):
            self.parent().settings_panel.voice_fx_editor.set_profiles(cfg.voice_profiles())

    def _on_rename_profile(self, profile_id: str, new_name: str) -> None:
        cfg = self._cfg()
        if cfg and hasattr(cfg, "rename_voice_profile") and cfg.rename_voice_profile(profile_id, new_name):
            self.fx_editor.set_profiles(cfg.voice_profiles(), profile_id)
            if hasattr(self.parent(), "settings_panel"):
                self.parent().settings_panel.voice_fx_editor.set_profiles(cfg.voice_profiles())

    def _open_studio(self) -> None:
        from .voice_studio import VoiceStudioDialog
        cfg = self._cfg()
        if not cfg:
            return
        self._save_current_widgets()
        initial = self.narrator_combo.currentData() or cfg.get("selected_voice", "")
        if self._fx_target != NARRATOR_TARGET and self._choices.get(self._fx_target):
            initial = self._choices[self._fx_target]
        dlg = VoiceStudioDialog(self, cfg, self.catalog, language=self.language, initial_voice_id=initial)
        dlg.exec()
        self.catalog.refresh()
        self._voices = self.catalog.ordered(self.language)
        cur_narr = self.narrator_combo.currentData() or ""
        self.narrator_combo.blockSignals(True)
        self.narrator_combo.clear()
        self.narrator_combo.addItem("Voix principale (réglages)", AUTOMATIC)
        for voice in self._voices:
            self.narrator_combo.addItem(voice["name"], voice["id"])
        self.narrator_combo.setCurrentIndex(max(0, self.narrator_combo.findData(cur_narr)))
        self.narrator_combo.blockSignals(False)
        self._rebuild_table()
        if hasattr(cfg, "voice_profiles"):
            self.fx_editor.set_profiles(cfg.voice_profiles())

    def _on_delete_profile(self, profile_id: str) -> None:
        cfg = self._cfg()
        if cfg and hasattr(cfg, "delete_voice_profile") and cfg.delete_voice_profile(profile_id):
            self.fx_editor.set_profiles(cfg.voice_profiles())
            if hasattr(self.parent(), "settings_panel"):
                self.parent().settings_panel.voice_fx_editor.set_profiles(cfg.voice_profiles())

    def _test_current_fx_target(self) -> None:
        if self._tester and self._tester.isRunning():
            retire(self._tester)
            self._tester = None
            self.btn_fx_test.setText("Tester la voix")
            return
        if self._fx_target == NARRATOR_TARGET:
            self._test_narrator()
        else:
            target = self._fx_target
            self._test_character(target)

    def _on_voice_changed(self, target: str) -> None:
        """Another voice for the one being tested: test that voice instead of repeating the old one."""
        if self._tested == target and self._tester and self._tester.isRunning():
            if target == NARRATOR_TARGET:
                self._test_narrator()
            else:
                self._test_character(target)

    def _test_narrator(self) -> None:
        self._tested = NARRATOR_TARGET
        self._test_voice(self.narrator_combo.currentData() or "",
                         "Le narrateur lit le récit avec calme et clarté.", fx_provider=self._narrator_provider)

    def _test_character(self, character: str) -> None:
        self._tested = character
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
        self._test_voice(
            vid, self._sample_line(character),
            fx_provider=lambda c=character: (self._character_fx.get(c), getattr(self._cfg(), "get", lambda *_: "off")("humanize", "off")),
        )

    def _test_voice(self, voice_id: str, text: str, fx_provider) -> None:
        voice = self.catalog.get(voice_id) or self.catalog.default_voice(self.language)
        if not voice or not self.catalog.is_usable(voice):
            QMessageBox.information(self, "Tester", "Cette voix n'est pas encore installée.")
            return
        retire(self._tester)
        stop_everything()                       # never two voices together
        cfg = getattr(self.parent(), "config", None)
        speed = int(cfg.get("speed", 100)) / 100 if cfg else 1.0
        volume = int(cfg.get("volume", 95)) / 100 if cfg else 0.95
        humanize = cfg.get("humanize", "off") if cfg else "off"

        def effective_fx() -> tuple[dict, str]:
            """Same rule as the reading: the effects of a Studio voice stay under the settings made here."""
            fx, level = fx_provider()
            return combine_fx(voice.get("studio_fx"), fx).to_dict(), level

        worker = VoiceTestWorker(
            voice, speed=speed, volume=volume, text=text,
            humanize=humanize, loop=True, fx_provider=effective_fx,
            harmonize=self.chk_harmonize.isChecked(),
        )
        worker.done.connect(lambda _msg: self.btn_fx_test.setText("Tester la voix"))
        worker.failed.connect(lambda msg: (self.btn_fx_test.setText("Tester la voix"),
                                           QMessageBox.warning(self, "Test impossible", msg)))
        self._tester = worker
        self.btn_fx_test.setText("Arrêter le test")
        worker.start()

    def done(self, result: int) -> None:
        # Save, Cancel, Escape and the window cross all go through done(), unlike closeEvent.
        self._fx_debounce.stop()
        retire(self._tester)
        self._tester = None
        super().done(result)

    # ── Results ──────────────────────────────────────────────────────────────
    def narrator_voice(self) -> str:
        return self.narrator_combo.currentData() or ""

    def harmonize(self) -> bool:
        return self.chk_harmonize.isChecked()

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

    def narrator_fx(self) -> dict[str, float]:
        # Untouched sliders must not hide the effects chosen in the settings panel.
        return {} if VoiceTransform.from_dict(self._narrator_fx).is_neutral() else dict(self._narrator_fx)

    def character_fx(self) -> dict[str, dict[str, float]]:
        return {k: dict(v) for k, v in self._character_fx.items() if not VoiceTransform.from_dict(v).is_neutral()}
