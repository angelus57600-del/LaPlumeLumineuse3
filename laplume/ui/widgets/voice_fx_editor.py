"""Reusable precision voice editor: presets, saved profiles & 8 fine-grained sliders."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from laplume.tts.voice_fx import CUSTOM_PRESET_LABEL, VOICE_PRESETS, VOLUME_RANGE, VoiceTransform


def _compact_combo(combo: QComboBox) -> QComboBox:
    """Prevent long item labels from forcing horizontal overflow in narrow panels."""
    combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    combo.setMinimumWidth(0)
    combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return combo


class VoiceFxEditor(QWidget):
    """Preset selector + 8 millimeter-precision sliders + saved voice profiles."""

    changed = Signal(dict)
    profile_applied = Signal(dict)
    save_profile_requested = Signal(str)
    rename_profile_requested = Signal(str, str)
    delete_profile_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None, compact: bool = False,
                 show_profiles: bool = True, two_columns: bool = False) -> None:
        super().__init__(parent)
        self._updating = False
        self._fx = VoiceTransform()        # also holds the effects without a slider here (reverb, breath…)
        self._profiles: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6 if compact else 8)

        # Saved voice profiles row (create, rename, finalize, apply)
        self.combo_profile = _compact_combo(QComboBox())
        self.combo_profile.addItem("— Mes profils de voix —", "")
        self.combo_profile.currentIndexChanged.connect(self._on_profile_selected)
        self.btn_save_profile = QPushButton("Enregistrer…")
        self.btn_save_profile.setToolTip("Créer et finaliser un profil de voix réutilisable avec ces réglages")
        self.btn_save_profile.clicked.connect(self._ask_save_profile)
        self.btn_rename_profile = QPushButton("Renommer")
        self.btn_rename_profile.setToolTip("Renommer le profil de voix sélectionné")
        self.btn_rename_profile.clicked.connect(self._ask_rename_profile)
        self.btn_delete_profile = QPushButton("✕")
        self.btn_delete_profile.setToolTip("Supprimer le profil de voix sélectionné")
        self.btn_delete_profile.setFixedWidth(36)
        self.btn_delete_profile.setStyleSheet("padding: 0;")      # the theme padding hid the cross
        self.btn_delete_profile.clicked.connect(self._ask_delete_profile)

        if show_profiles:
            if compact and not two_columns:
                # Stack dropdown above buttons so narrow sidebars never clip horizontally
                layout.addWidget(self.combo_profile)
                prof_btns = QHBoxLayout()
                prof_btns.setSpacing(4)
                prof_btns.addWidget(self.btn_save_profile, 1)
                prof_btns.addWidget(self.btn_rename_profile, 1)
                prof_btns.addWidget(self.btn_delete_profile)
                layout.addLayout(prof_btns)
            else:
                prof_row = QHBoxLayout()
                prof_row.setSpacing(4)
                prof_row.addWidget(self.combo_profile, 1)
                prof_row.addWidget(self.btn_save_profile)
                prof_row.addWidget(self.btn_rename_profile)
                prof_row.addWidget(self.btn_delete_profile)
                layout.addLayout(prof_row)

        # Preset row + Reset button
        top = QHBoxLayout()
        top.setSpacing(6)
        self.combo_preset = _compact_combo(QComboBox())
        for name, *_ in VOICE_PRESETS:
            self.combo_preset.addItem(name, name)
        self.combo_preset.addItem(CUSTOM_PRESET_LABEL, CUSTOM_PRESET_LABEL)
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)

        self.btn_reset = QPushButton("Réinitialiser")
        self.btn_reset.setToolTip("Remettre tous les paramètres de la voix à Normal")
        self.btn_reset.clicked.connect(self.reset)

        top.addWidget(self.combo_preset, 1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        # 8 precision sliders (matching Studio Vocal full ranges)
        self.slider_pitch, self.lbl_pitch = self._make_slider(-120, 120, 0, "0.0 dt",
            "Hauteur de la voix en demi-tons (-12 à +12, précision 0,1)")
        self.slider_formant, self.lbl_formant = self._make_slider(75, 135, 100, "1.00",
            "Timbre / taille du conduit vocal (0,75 = très massif, 1,35 = très fin/enfantin)")
        self.slider_expr, self.lbl_expr = self._make_slider(50, 150, 100, "1.00×",
            "Expressivité de l'intonation (0,50 = posée/calme, 1,50 = très expressive)")
        self.slider_speed, self.lbl_speed = self._make_slider(60, 160, 100, "1.00×",
            "Vitesse de parole sans modifier la hauteur (0,60× à 1,60×)")
        self.slider_volume, self.lbl_volume = self._make_slider(*VOLUME_RANGE, 100, "100 %",
            "Volume relatif de cette voix (10 % à 200 %)")
        self.slider_bass, self.lbl_bass = self._make_slider(-20, 20, 0, "0.0 dB",
            "Graves / chaleur de la voix (-10 à +10 dB)")
        self.slider_treble, self.lbl_treble = self._make_slider(-20, 20, 0, "0.0 dB",
            "Aigus / clarté de la voix (-10 à +10 dB)")
        self.slider_pause, self.lbl_pause = self._make_slider(50, 200, 100, "1.00×",
            "Durée des pauses après les phrases de cette voix (0,50× à 2,00×)")

        controls = [
            ("Hauteur", self.slider_pitch, self.lbl_pitch),
            ("Timbre / Âge", self.slider_formant, self.lbl_formant),
            ("Expressivité", self.slider_expr, self.lbl_expr),
            ("Vitesse", self.slider_speed, self.lbl_speed),
            ("Volume voix", self.slider_volume, self.lbl_volume),
            ("Graves", self.slider_bass, self.lbl_bass),
            ("Aigus", self.slider_treble, self.lbl_treble),
            ("Pauses", self.slider_pause, self.lbl_pause),
        ]

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4 if compact else 6)

        for idx, (title, slider, value_lbl) in enumerate(controls):
            lbl = QLabel(title)
            lbl.setObjectName("Muted")
            lbl.setToolTip(slider.toolTip())
            if two_columns:
                row, col_off = idx % 4, (idx // 4) * 3
            else:
                row, col_off = idx, 0
            grid.addWidget(lbl, row, col_off)
            grid.addWidget(slider, row, col_off + 1)
            grid.addWidget(value_lbl, row, col_off + 2)
            slider.valueChanged.connect(self._on_slider_changed)

        layout.addLayout(grid)

    @staticmethod
    def _make_slider(lo: int, hi: int, default: int, initial_text: str, tooltip: str) -> tuple[QSlider, QLabel]:
        slider = QSlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(default)
        slider.setMinimumWidth(40)
        slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        slider.setToolTip(tooltip)
        lbl = QLabel(initial_text)
        lbl.setMinimumWidth(44)
        lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return slider, lbl

    def set_profiles(self, profiles: list[dict], selected_id: str = "") -> None:
        self._profiles = list(profiles or [])
        self.combo_profile.blockSignals(True)
        self.combo_profile.clear()
        self.combo_profile.addItem("— Mes profils de voix —", "")
        for prof in self._profiles:
            if prof.get("id") and prof.get("name"):
                self.combo_profile.addItem(prof["name"], prof["id"])
        idx = self.combo_profile.findData(selected_id) if selected_id else 0
        self.combo_profile.setCurrentIndex(max(0, idx))
        self.combo_profile.blockSignals(False)

    def selected_profile(self) -> dict | None:
        pid = self.combo_profile.currentData() or ""
        return next((p for p in self._profiles if p.get("id") == pid), None)

    def _on_profile_selected(self, _index: int) -> None:
        prof = self.selected_profile()
        if not prof:
            return
        self.set_value(prof.get("voice_fx"), emit=True)
        self.profile_applied.emit(dict(prof))

    def _ask_save_profile(self) -> None:
        current = self.selected_profile()
        default = current["name"] if current else ""
        name, ok = QInputDialog.getText(
            self, "Finaliser le profil de voix",
            "Nom du profil de voix (ex. Léo Enfant, Narrateur Doux…) :",
            text=default,
        )
        name = name.strip()
        if ok and name:
            self.save_profile_requested.emit(name)

    def _ask_rename_profile(self) -> None:
        prof = self.selected_profile()
        if not prof:
            QMessageBox.information(self, "Renommer un profil", "Sélectionnez d'abord un profil enregistré dans la liste.")
            return
        name, ok = QInputDialog.getText(
            self, "Renommer le profil de voix",
            "Nouveau nom du profil :",
            text=prof.get("name", ""),
        )
        name = name.strip()
        if ok and name:
            self.rename_profile_requested.emit(prof["id"], name)

    def _ask_delete_profile(self) -> None:
        prof = self.selected_profile()
        if not prof:
            return
        if QMessageBox.question(
            self, "Supprimer le profil", f"Supprimer le profil « {prof.get('name', '')} » ?"
        ) == QMessageBox.Yes:
            self.delete_profile_requested.emit(prof["id"])

    def value(self) -> dict[str, float | int]:
        return VoiceTransform(**{**self._fx.to_dict(), **dict(
            pitch_semitones=self.slider_pitch.value() / 10.0,
            formant_ratio=self.slider_formant.value() / 100.0,
            speed=self.slider_speed.value() / 100.0,
            pitch_range=self.slider_expr.value() / 100.0,
            volume_pct=self.slider_volume.value(),
            bass_db=self.slider_bass.value() / 2.0,
            treble_db=self.slider_treble.value() / 2.0,
            pause_scale=self.slider_pause.value() / 100.0,
        )}).to_dict()

    def set_value(self, fx: dict | VoiceTransform | None, emit: bool = False) -> None:
        tr = VoiceTransform.from_dict(fx)
        self._fx = tr
        self._updating = True
        try:
            self.slider_pitch.setValue(int(round(tr.pitch_semitones * 10.0)))
            self.slider_formant.setValue(int(round(tr.formant_ratio * 100.0)))
            self.slider_expr.setValue(int(round(tr.pitch_range * 100.0)))
            self.slider_speed.setValue(int(round(tr.speed * 100.0)))
            self.slider_volume.setValue(int(tr.volume_pct))
            self.slider_bass.setValue(int(round(tr.bass_db * 2.0)))
            self.slider_treble.setValue(int(round(tr.treble_db * 2.0)))
            self.slider_pause.setValue(int(round(tr.pause_scale * 100.0)))
            self._sync_labels_and_preset(tr)
        finally:
            self._updating = False
        if emit:
            self.changed.emit(tr.to_dict())

    def reset(self) -> None:
        self.set_value(VoiceTransform(), emit=True)

    def _sync_labels_and_preset(self, tr: VoiceTransform) -> None:
        self.lbl_pitch.setText(f"{tr.pitch_semitones:+.1f} dt" if tr.pitch_semitones else "0.0 dt")
        self.lbl_formant.setText(f"{tr.formant_ratio:.2f}")
        self.lbl_expr.setText(f"{tr.pitch_range:.2f}×")
        self.lbl_speed.setText(f"{tr.speed:.2f}×")
        self.lbl_volume.setText(f"{tr.volume_pct} %")
        self.lbl_bass.setText(f"{tr.bass_db:+.1f} dB" if tr.bass_db else "0.0 dB")
        self.lbl_treble.setText(f"{tr.treble_db:+.1f} dB" if tr.treble_db else "0.0 dB")
        self.lbl_pause.setText(f"{tr.pause_scale:.2f}×")
        preset = VoiceTransform.from_dict({**tr.to_dict(), "volume_pct": 100}).preset_name()
        idx = self.combo_preset.findData(preset)
        if idx >= 0 and self.combo_preset.currentIndex() != idx:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx)
            self.combo_preset.blockSignals(False)

    def _on_preset_changed(self, _index: int) -> None:
        if self._updating:
            return
        preset = self.combo_preset.currentData()
        if not preset or preset == CUSTOM_PRESET_LABEL:
            return
        fx = VoiceTransform.from_preset(preset)
        fx.volume_pct = self.slider_volume.value()    # an effect does not change the chosen volume
        self.set_value(fx, emit=True)

    def _on_slider_changed(self, _val: int) -> None:
        if self._updating:
            return
        tr = VoiceTransform.from_dict(self.value())
        self._sync_labels_and_preset(tr)
        self.changed.emit(tr.to_dict())
