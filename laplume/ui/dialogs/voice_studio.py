"""« Studio Vocal » : full voice creation and modification studio with sliders, presets & custom voices."""
from __future__ import annotations

from laplume.tts.natural import preferred_clone_index

import re
import shutil
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialogButtonBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QSlider, QTabWidget, QVBoxLayout, QWidget,
)

from laplume.storage import paths
from laplume.storage.config import Config
from laplume.tts.base import trim_silence
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.player import AudioPlayer
from laplume.tts.voice_design import (
    QWEN_DESIGN_ENGINE, VoiceDesignWorker, build_voice_description,
)
from laplume.tts.voice_fx import (
    CUSTOM_PRESET_LABEL, SPECIAL_FILTERS, STUDIO_PRESETS, VoiceTransform,
)
from laplume.tts.voice_test import TEST_SENTENCE, VoiceTestWorker

from .base import Dialog
from .engine_install import EngineInstallDialog
from .voice_recorder import VoiceRecorderDialog, convert_to_reference_wav


class _ResetSlider(QSlider):
    """Horizontal slider that resets to its default value on double-click."""

    def __init__(self, lo: int, hi: int, default: int, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Horizontal, parent)
        self._default = default
        self.setRange(lo, hi)
        self.setValue(default)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.setValue(self._default)
        event.accept()


def _safe_slug(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", name.lower()).strip("_") or "voix"


class VoiceStudioDialog(Dialog):
    """Complete Studio Vocal dialog: modify any voice with 3 slider categories and save new voices."""

    voices_changed = Signal()

    def __init__(self, parent: QWidget | None, config: Config, catalog: VoiceCatalog,
                 language: str = "fr", initial_voice_id: str = "") -> None:
        super().__init__(
            parent,
            "Studio Vocal — Création & Modification de Voix",
            "Ajustez finement n'importe quelle voix (double-clic sur un curseur pour le remettre à zéro), "
            "testez en direct et sauvegardez vos voix personnalisées.",
            width=480,
        )
        self.config = config
        self.catalog = catalog
        self.language = language
        self._updating = False
        self._tester: VoiceTestWorker | None = None
        self._design_worker: VoiceDesignWorker | None = None
        self._design_audio: np.ndarray | None = None
        self._design_sr: int = 24000
        self._design_player = AudioPlayer()
        self._fx_debounce = QTimer(self)
        self._fx_debounce.setSingleShot(True)
        self._fx_debounce.setInterval(60)
        self._fx_debounce.timeout.connect(self._notify_live_test)

        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)

        # ── Tab 1 : Modifier / Cloner une voix ───────────────────────────────
        tab_mod = QWidget()
        mod_layout = QVBoxLayout(tab_mod)
        mod_layout.setContentsMargins(6, 8, 6, 6)
        mod_layout.setSpacing(8)

        # ── 1. Saved Studio voices + Base voice selection ────────────────────
        top_box = QGroupBox("Voix de base & Voix personnalisées")
        top_grid = QGridLayout(top_box)
        top_grid.setHorizontalSpacing(8)
        top_grid.setVerticalSpacing(6)

        self.combo_saved = QComboBox()
        self.combo_saved.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_saved.currentIndexChanged.connect(self._on_saved_selected)
        btn_dup = QPushButton("Dupliquer")
        btn_dup.clicked.connect(self._duplicate_voice)
        btn_del = QPushButton("Supprimer")
        btn_del.setObjectName("Danger")
        btn_del.clicked.connect(self._delete_voice)

        top_grid.addWidget(QLabel("Voix sauvegardées :"), 0, 0)
        top_grid.addWidget(self.combo_saved, 0, 1)
        top_grid.addWidget(btn_dup, 0, 2)
        top_grid.addWidget(btn_del, 0, 3)

        self.combo_base = QComboBox()
        self.combo_base.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        top_grid.setColumnStretch(1, 1)
        btn_record_mic = QPushButton("Enregistrer au micro…")
        btn_record_mic.setToolTip("Enregistrer 15–30 s de votre voix au micro pour Pocket TTS / Qwen3-TTS Base")
        btn_record_mic.clicked.connect(self._record_from_mic)
        btn_import_audio = QPushButton("Importer .wav / .mp3…")
        btn_import_audio.setToolTip("Importer un fichier .wav ou .mp3 pour clonage local (Pocket TTS / Qwen3-TTS Base)")
        btn_import_audio.clicked.connect(self._import_audio_clip)

        top_grid.addWidget(QLabel("Voix de base :"), 1, 0)
        top_grid.addWidget(self.combo_base, 1, 1)
        top_grid.addWidget(btn_record_mic, 1, 2)
        top_grid.addWidget(btn_import_audio, 1, 3)

        self.combo_preset = QComboBox()
        for name, _ in STUDIO_PRESETS:
            self.combo_preset.addItem(name, name)
        self.combo_preset.addItem(CUSTOM_PRESET_LABEL, CUSTOM_PRESET_LABEL)
        self.combo_preset.currentIndexChanged.connect(self._on_preset_changed)
        btn_reset = QPushButton("Réinitialiser")
        btn_reset.setToolTip("Remettre tous les curseurs sur Normal")
        btn_reset.clicked.connect(self.reset_sliders)

        top_grid.addWidget(QLabel("Préréglage rapide :"), 2, 0)
        top_grid.addWidget(self.combo_preset, 2, 1, 1, 2)
        top_grid.addWidget(btn_reset, 2, 3)

        mod_layout.addWidget(top_box)

        # ── 2. Scrollable 3-category slider panels ───────────────────────────
        scroll_inner = QWidget()
        scroll_layout = QVBoxLayout(scroll_inner)
        scroll_layout.setContentsMargins(0, 0, 4, 0)
        scroll_layout.setSpacing(10)

        # Category A: Identité
        grp_id = QGroupBox("A. Identité de la voix (Âge, Genre, Morphologie)")
        grid_id = QGridLayout(grp_id)
        self.sl_pitch, self.lb_pitch = self._add_slider(
            grid_id, 0, "Hauteur (Pitch)", -120, 120, 0, "0.0 dt",
            "Rend la voix plus grave ou plus aiguë (-12 à +12 demi-tons). Double-clic = 0.")
        self.sl_formant, self.lb_formant = self._add_slider(
            grid_id, 1, "Timbre / Âge (Formants)", 75, 135, 100, "1.00",
            "Taille du conduit vocal : 0.75 (massif) à 1.35 (enfantin). Double-clic = 1.00.")
        self.sl_speed, self.lb_speed = self._add_slider(
            grid_id, 2, "Vitesse (Débit)", 60, 160, 100, "1.00×",
            "Accélère ou ralentit sans changer la hauteur (0.60× à 1.60×). Double-clic = 1.00×.")
        self.sl_expr, self.lb_expr = self._add_slider(
            grid_id, 3, "Expressivité (Intonation)", 50, 150, 100, "1.00",
            "0.50 (calme / monotone) à 1.50 (très expressif / dynamique). Double-clic = 1.00.")
        scroll_layout.addWidget(grp_id)

        # Category B: Texture & Couleur sonore
        grp_tex = QGroupBox("B. Texture & Couleur sonore")
        grid_tex = QGridLayout(grp_tex)
        self.sl_bass, self.lb_bass = self._add_slider(
            grid_tex, 0, "Chaleur (Basses)", -20, 20, 0, "0.0 dB",
            "Profondeur et coffre de la voix (-10 à +10 dB). Double-clic = 0 dB.")
        self.sl_treble, self.lb_treble = self._add_slider(
            grid_tex, 1, "Clarté / Présence (Aigus)", -20, 20, 0, "0.0 dB",
            "Voix plus cristalline ou plus étouffée (-10 à +10 dB). Double-clic = 0 dB.")
        self.sl_breath, self.lb_breath = self._add_slider(
            grid_tex, 2, "Souffle / Douceur", 0, 100, 0, "0 %",
            "Texture douce, aérienne ou chuchotée (0 % à 100 %). Double-clic = 0 %.")
        self.sl_grit, self.lb_grit = self._add_slider(
            grid_tex, 3, "Grain / Voix rauque", 0, 100, 0, "0 %",
            "Légère rugosité pour vieillard, guerrier ou créature (0 % à 100 %). Double-clic = 0 %.")
        scroll_layout.addWidget(grp_tex)

        # Category C: Espace & Effets spéciaux
        grp_fx = QGroupBox("C. Espace & Effets spéciaux")
        grid_fx = QGridLayout(grp_fx)
        self.sl_reverb, self.lb_reverb = self._add_slider(
            grid_fx, 0, "Réverbération (Espace)", 0, 100, 0, "0 %",
            "0 % (sec) à 100 % (cathédrale / caverne / pensée intérieure). Double-clic = 0 %.")
        self.sl_echo, self.lb_echo = self._add_slider(
            grid_fx, 1, "Écho (Délai)", 0, 100, 0, "0 %",
            "Ajoute un écho (0 % à 100 %). Double-clic = 0 %.")
        self.combo_echo_time = QComboBox()
        self.combo_echo_time.addItem("Écho court", "court")
        self.combo_echo_time.addItem("Écho long", "long")
        self.combo_echo_time.currentIndexChanged.connect(self._on_any_control_changed)
        grid_fx.addWidget(self.combo_echo_time, 1, 3)

        self.sl_double, self.lb_double = self._add_slider(
            grid_fx, 2, "Double voix / Harmonie", 0, 100, 0, "0 %",
            "Superpose une seconde voix décalée à -5 demi-tons (démon / divinité). Double-clic = 0 %.")

        lbl_flt = QLabel("Filtre spécial")
        lbl_flt.setObjectName("Muted")
        self.combo_filter = QComboBox()
        for flt in SPECIAL_FILTERS:
            self.combo_filter.addItem(flt, flt)
        self.combo_filter.currentIndexChanged.connect(self._on_any_control_changed)
        grid_fx.addWidget(lbl_flt, 3, 0)
        grid_fx.addWidget(self.combo_filter, 3, 1, 1, 3)
        scroll_layout.addWidget(grp_fx)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(scroll_inner)
        scroll.setMinimumHeight(175)
        mod_layout.addWidget(scroll, 1)

        # ── 3. Live test & Save as new voice bar ─────────────────────────────
        test_row = QHBoxLayout()
        self.test_edit = QLineEdit(TEST_SENTENCE)
        self.test_edit.setPlaceholderText("Texte de test personnalisé…")
        self.btn_test = QPushButton("Tester la voix")
        self.btn_test.setObjectName("Primary")
        self.btn_test.clicked.connect(self._toggle_test)
        test_row.addWidget(QLabel("Texte de test :"))
        test_row.addWidget(self.test_edit, 1)
        test_row.addWidget(self.btn_test)
        mod_layout.addLayout(test_row)

        save_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Nom de la nouvelle voix (ex. Lunia - Enfant, Narrateur Grave)…")
        self.btn_save = QPushButton("Enregistrer")
        self.btn_save.setToolTip("Modifiez le nom pour renommer la voix sélectionnée. Pour créer une voix, choisissez Nouvelle voix Studio.")
        self.btn_save.setObjectName("Primary")
        self.btn_save.clicked.connect(self._save_as_new_voice)
        save_row.addWidget(QLabel("Nom :"))
        save_row.addWidget(self.name_edit, 1)
        save_row.addWidget(self.btn_save)
        mod_layout.addLayout(save_row)

        for page, title in ((tab_mod, "Modifier / Cloner une voix"),
                            (self._build_ai_design_tab(), "Créer par description IA (Qwen3-TTS)")):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(page)
            self.tabs.addTab(area, title)
        available = self.screen().availableGeometry()
        self.resize(min(950, int(available.width() * .96)), min(840, int(available.height() * .92)))

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setObjectName("Muted")
        self.body.addWidget(self.status_lbl)

        self.add_buttons(QDialogButtonBox.Close)
        self._populate_voices(initial_voice_id)
        self._populate_saved(initial_voice_id)
        self._on_saved_selected(self.combo_saved.currentIndex())

    # ── Tab 2 : Créer une voix par description IA (Qwen3-TTS VoiceDesign) ────
    def _build_ai_design_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(10)

        info = QLabel(
            "Créez une voix 100 % originale et locale à partir d'une description en français "
            "(moteur Qwen3-TTS VoiceDesign sur votre carte graphique NVIDIA), puis utilisez-la "
            "directement avec Pocket TTS ou Qwen3-TTS Base."
        )
        info.setWordWrap(True)
        info.setObjectName("Muted")
        layout.addWidget(info)

        # Quick selectors: Type / Âge / Tonalité
        sel_box = QGroupBox("Caractéristiques rapides")
        sel_grid = QGridLayout(sel_box)
        self.combo_ai_type = QComboBox()
        self.combo_ai_type.addItems(["Masculine", "Féminine", "Neutre / Enfant"])
        self.combo_ai_age = QComboBox()
        self.combo_ai_age.addItems(["Adulte", "Jeune adulte", "Adolescent", "Enfant", "Senior / Âgé"])
        self.combo_ai_tone = QComboBox()
        self.combo_ai_tone.addItems(["Naturelle", "Grave", "Très grave", "Claire", "Aiguë"])
        for cb in (self.combo_ai_type, self.combo_ai_age, self.combo_ai_tone):
            cb.currentIndexChanged.connect(self._sync_ai_description)

        sel_grid.addWidget(QLabel("Type de voix :"), 0, 0)
        sel_grid.addWidget(self.combo_ai_type, 0, 1)
        sel_grid.addWidget(QLabel("Âge apparent :"), 0, 2)
        sel_grid.addWidget(self.combo_ai_age, 0, 3)
        sel_grid.addWidget(QLabel("Tonalité :"), 0, 4)
        sel_grid.addWidget(self.combo_ai_tone, 0, 5)
        layout.addWidget(sel_box)

        layout.addWidget(QLabel("Description de la voix (modifiable librement) :"))
        self.ai_desc_edit = QPlainTextEdit()
        self.ai_desc_edit.setMaximumHeight(80)
        layout.addWidget(self.ai_desc_edit)
        self._sync_ai_description()

        layout.addWidget(QLabel("Texte de prévisualisation (sert aussi d'échantillon de référence) :"))
        self.ai_text_edit = QPlainTextEdit(
            "Bonjour, je suis votre nouvelle voix de synthèse. "
            "Je lis vos histoires avec une intonation naturelle, fluide et chaleureuse, "
            "pour donner vie à chacun de vos personnages."
        )
        self.ai_text_edit.setMaximumHeight(85)
        layout.addWidget(self.ai_text_edit)

        gen_row = QHBoxLayout()
        self.btn_ai_generate = QPushButton("Générer la voix IA")
        self.btn_ai_generate.setObjectName("Primary")
        self.btn_ai_generate.clicked.connect(self._start_ai_design)
        self.btn_ai_play = QPushButton("Écouter l'aperçu")
        self.btn_ai_play.setEnabled(False)
        self.btn_ai_play.clicked.connect(self._play_ai_preview)
        self.btn_ai_export = QPushButton("Exporter WAV…")
        self.btn_ai_export.setEnabled(False)
        self.btn_ai_export.clicked.connect(self._export_ai_wav)
        gen_row.addWidget(self.btn_ai_generate)
        gen_row.addWidget(self.btn_ai_play)
        gen_row.addWidget(self.btn_ai_export)
        layout.addLayout(gen_row)

        self.ai_progress = QProgressBar()
        self.ai_progress.setRange(0, 100)
        self.ai_progress.setValue(0)
        self.ai_progress.setFormat("Création de la voix : %p %")
        self.ai_progress.setFixedHeight(18)
        self.ai_progress.hide()
        layout.addWidget(self.ai_progress)

        self._ai_prog_timer = QTimer(self)
        self._ai_prog_timer.setInterval(350)
        self._ai_prog_timer.timeout.connect(self._tick_ai_progress)

        save_box = QGroupBox("Enregistrer la voix générée dans La Plume Lumineuse")
        save_grid = QGridLayout(save_box)
        self.ai_name_edit = QLineEdit()
        self.ai_name_edit.setPlaceholderText("Nom de la voix (ex. Narrateur Chaleureux, Ado Kael)…")
        self.combo_ai_target = QComboBox()
        self.combo_ai_target.addItem("Pocket TTS (accès clonage requis)", "pocket")
        self.combo_ai_target.addItem("Qwen3-TTS Base (NVIDIA)", "qwen_clone")
        self.combo_ai_target.setCurrentIndex(preferred_clone_index())
        self.ai_dir_edit = QLineEdit(str(paths.RECORDED_VOICES_DIR))
        self.ai_dir_edit.setToolTip("Dossier où enregistrer le fichier .wav de la voix créée")
        btn_ai_dir = QPushButton("Parcourir…")
        btn_ai_dir.clicked.connect(self._pick_ai_save_dir)
        self.btn_ai_save = QPushButton("Enregistrer dans mes voix")
        self.btn_ai_save.setObjectName("Primary")
        self.btn_ai_save.setEnabled(False)
        self.btn_ai_save.clicked.connect(self._save_ai_voice)
        save_grid.addWidget(QLabel("Nom :"), 0, 0)
        save_grid.addWidget(self.ai_name_edit, 0, 1)
        save_grid.addWidget(QLabel("Moteur :"), 0, 2)
        save_grid.addWidget(self.combo_ai_target, 0, 3)
        save_grid.addWidget(QLabel("Dossier :"), 1, 0)
        save_grid.addWidget(self.ai_dir_edit, 1, 1, 1, 2)
        save_grid.addWidget(btn_ai_dir, 1, 3)
        save_grid.addWidget(self.btn_ai_save, 2, 0, 1, 4)
        layout.addWidget(save_box)
        layout.addStretch()
        return tab

    def _sync_ai_description(self) -> None:
        desc = build_voice_description(
            self.combo_ai_type.currentText(),
            self.combo_ai_age.currentText(),
            self.combo_ai_tone.currentText(),
        )
        self.ai_desc_edit.setPlainText(desc)

    def _start_ai_design(self) -> None:
        if not QWEN_DESIGN_ENGINE.available():
            err = QWEN_DESIGN_ENGINE.disk_space_error()
            if err:
                QMessageBox.warning(self, "Espace disque insuffisant", err)
                return
            reply = QMessageBox.question(
                self,
                "Installer Qwen3-TTS VoiceDesign",
                "Le moteur local Qwen3-TTS VoiceDesign n'est pas encore installé "
                f"({QWEN_DESIGN_ENGINE.install_size}).\n\n"
                "Voulez-vous l'installer maintenant (une seule fois) ?",
            )
            if reply != QMessageBox.Yes:
                return
            installer = EngineInstallDialog(self, QWEN_DESIGN_ENGINE)
            installer.exec()
            if not installer.success:
                return
        text = self.ai_text_edit.toPlainText().strip()
        instruct = self.ai_desc_edit.toPlainText().strip()
        if not text or not instruct:
            QMessageBox.information(self, "Champs requis", "Renseignez la description de la voix et le texte d'aperçu.")
            return
        self.btn_ai_generate.setEnabled(False)
        self.btn_ai_play.setEnabled(False)
        self.btn_ai_export.setEnabled(False)
        self.btn_ai_save.setEnabled(False)
        self._set_ai_ready_highlight(False)
        self.ai_progress.setValue(5)
        self.ai_progress.setFormat("Création de la voix IA… %p %")
        self.ai_progress.show()
        self._ai_prog_timer.start()
        self.status_lbl.setText("Génération de la voix IA en cours (Qwen3-TTS VoiceDesign)…")
        worker = VoiceDesignWorker(text, instruct, language="French")
        worker.status.connect(self.status_lbl.setText)
        worker.ready.connect(self._on_ai_design_ready)
        worker.failed.connect(self._on_ai_design_failed)
        self._design_worker = worker
        worker.start()

    def _tick_ai_progress(self) -> None:
        val = self.ai_progress.value()
        if val < 92:
            step = 4 if val < 45 else (2 if val < 75 else 1)
            self.ai_progress.setValue(min(92, val + step))

    def _set_ai_ready_highlight(self, ready: bool) -> None:
        style = (
            "QPushButton { background-color: #16a34a; color: #ffffff; font-weight: 700; "
            "border: 2px solid #4ade80; border-radius: 6px; padding: 6px 12px; }"
            "QPushButton:hover { background-color: #15803d; }"
        ) if ready else ""
        self.btn_ai_play.setStyleSheet(style)
        self.btn_ai_save.setStyleSheet(style)

    def _on_ai_design_ready(self, audio, sr: int) -> None:
        self._ai_prog_timer.stop()
        self.ai_progress.setValue(100)
        self.ai_progress.setFormat("Voix prête ! 100 %")
        self.ai_progress.show()
        self._design_audio = np.asarray(audio, dtype=np.float32)
        self._design_sr = int(sr)
        self.btn_ai_generate.setEnabled(True)
        self.btn_ai_play.setEnabled(True)
        self.btn_ai_export.setEnabled(True)
        self.btn_ai_save.setEnabled(True)
        self._set_ai_ready_highlight(True)
        self.status_lbl.setText("Voix IA prête (100 %) ! Cliquez sur « Écouter l'aperçu » ou « Enregistrer dans mes voix ».")
        self._play_ai_preview()

    def _on_ai_design_failed(self, msg: str) -> None:
        self._ai_prog_timer.stop()
        self.ai_progress.hide()
        self._set_ai_ready_highlight(False)
        self.btn_ai_generate.setEnabled(True)
        self.status_lbl.setText(msg)
        QMessageBox.warning(self, "Création IA impossible", msg)

    def _play_ai_preview(self) -> None:
        if self._design_audio is None or len(self._design_audio) == 0:
            return
        self._design_player.stop()
        clip = self._design_audio.copy()
        sr = self._design_sr
        threading.Thread(target=lambda: self._design_player.play(clip, sr), daemon=True).start()

    def _export_ai_wav(self) -> None:
        if self._design_audio is None or len(self._design_audio) == 0:
            return
        import soundfile as sf
        default_name = f"{_safe_slug(self.ai_name_edit.text().strip() or 'voix_ia')}.wav"
        target, _ = QFileDialog.getSaveFileName(self, "Exporter la voix en WAV", default_name, "Audio WAV (*.wav)")
        if not target:
            return
        cleaned = trim_silence(self._design_audio, self._design_sr)
        sf.write(target, np.clip(cleaned, -1.0, 1.0), self._design_sr, subtype="PCM_16")
        self.status_lbl.setText(f"Audio WAV exporté : {target}")

    def _pick_ai_save_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choisir le dossier où enregistrer la voix IA",
            self.ai_dir_edit.text().strip() or str(paths.RECORDED_VOICES_DIR),
        )
        if folder:
            self.ai_dir_edit.setText(folder)

    def _save_ai_voice(self) -> None:
        if self._design_audio is None or len(self._design_audio) == 0:
            return
        name = self.ai_name_edit.text().strip()
        if not name:
            QMessageBox.information(self, "Nom requis", "Donnez un nom à votre nouvelle voix IA.")
            self.ai_name_edit.setFocus()
            return
        import soundfile as sf
        save_dir = Path(self.ai_dir_edit.text().strip()) if self.ai_dir_edit.text().strip() else paths.RECORDED_VOICES_DIR
        save_dir.mkdir(parents=True, exist_ok=True)
        slug = _safe_slug(name)
        dest = save_dir / f"{slug}.wav"
        cleaned = trim_silence(self._design_audio, self._design_sr)
        sf.write(str(dest), np.clip(cleaned, -1.0, 1.0), self._design_sr, subtype="PCM_16")

        engine = self.combo_ai_target.currentData() or "pocket"
        prefix = "POCKET" if engine == "pocket" else "QWEN_CLONE"
        vid = f"{prefix}::{slug}"
        vtype = self.combo_ai_type.currentText().lower()
        age = self.combo_ai_age.currentText().lower()
        gender = "enfant" if "enfant" in age else ("ado" if "ado" in age else ("femme" if "fém" in vtype else "homme"))
        portable = paths.to_portable(dest)
        voices = [v for v in self.config.custom_voices(engine) if v.get("id") != vid]
        voices.append({
            "id": vid, "name": f"{name} (IA)", "engine": engine, "language": self.language,
            "gender": gender, "prompt": portable, "speaker_wav": portable, "is_custom": True,
        })
        self.config.data["custom_voices"][engine] = voices
        self.config.save()
        self.catalog.refresh()
        self._populate_voices(vid)
        self.voices_changed.emit()
        self.status_lbl.setText(f"Voix IA « {name} (IA) » enregistrée et disponible pour tous vos personnages !")

    def _add_slider(self, grid: QGridLayout, row: int, label: str, lo: int, hi: int,
                    default: int, init_text: str, tooltip: str) -> tuple[_ResetSlider, QLabel]:
        lbl = QLabel(label)
        lbl.setObjectName("Muted")
        lbl.setToolTip(tooltip)
        sl = _ResetSlider(lo, hi, default)
        sl.setToolTip(tooltip)
        val = QLabel(init_text)
        val.setMinimumWidth(62)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sl.valueChanged.connect(self._on_any_control_changed)
        grid.addWidget(lbl, row, 0)
        grid.addWidget(sl, row, 1)
        grid.addWidget(val, row, 2)
        return sl, val

    # ── Data population ──────────────────────────────────────────────────────
    def _populate_voices(self, select_id: str = "") -> None:
        self.combo_base.blockSignals(True)
        self.combo_base.clear()
        for voice in self.catalog.ordered(self.language):
            if voice.get("is_studio"):
                continue
            self.combo_base.addItem(f"{voice['name']}  [{voice['engine']}]", voice["id"])
        idx = self.combo_base.findData(select_id) if select_id else 0
        self.combo_base.setCurrentIndex(max(0, idx))
        self.combo_base.blockSignals(False)

    def _populate_saved(self, select_id: str = "") -> None:
        self.combo_saved.blockSignals(True)
        self.combo_saved.clear()
        self.combo_saved.addItem("— Nouvelle voix Studio —", "")
        for prof in self.config.voice_profiles():
            if prof.get("id") and prof.get("name"):
                self.combo_saved.addItem(f"★ {prof['name']}", prof["id"])
        idx = self.combo_saved.findData(select_id) if select_id else 0
        self.combo_saved.setCurrentIndex(max(0, idx))
        self.combo_saved.blockSignals(False)

    # ── Transform get / set ──────────────────────────────────────────────────
    def current_transform(self) -> VoiceTransform:
        return VoiceTransform(
            pitch_semitones=self.sl_pitch.value() / 10.0,
            formant_ratio=self.sl_formant.value() / 100.0,
            speed=self.sl_speed.value() / 100.0,
            pitch_range=self.sl_expr.value() / 100.0,
            bass_db=self.sl_bass.value() / 2.0,
            treble_db=self.sl_treble.value() / 2.0,
            breathiness=self.sl_breath.value(),
            grit=self.sl_grit.value(),
            reverb=self.sl_reverb.value(),
            echo=self.sl_echo.value(),
            echo_time=self.combo_echo_time.currentData() or "court",
            double_voice=self.sl_double.value(),
            special_filter=self.combo_filter.currentData() or "Aucun",
        )

    def set_transform(self, fx: VoiceTransform | dict | None) -> None:
        tr = VoiceTransform.from_dict(fx)
        self._updating = True
        try:
            self.sl_pitch.setValue(int(round(tr.pitch_semitones * 10.0)))
            self.sl_formant.setValue(int(round(tr.formant_ratio * 100.0)))
            self.sl_speed.setValue(int(round(tr.speed * 100.0)))
            self.sl_expr.setValue(int(round(tr.pitch_range * 100.0)))
            self.sl_bass.setValue(int(round(tr.bass_db * 2.0)))
            self.sl_treble.setValue(int(round(tr.treble_db * 2.0)))
            self.sl_breath.setValue(int(tr.breathiness))
            self.sl_grit.setValue(int(tr.grit))
            self.sl_reverb.setValue(int(tr.reverb))
            self.sl_echo.setValue(int(tr.echo))
            self.combo_echo_time.setCurrentIndex(max(0, self.combo_echo_time.findData(tr.echo_time)))
            self.sl_double.setValue(int(tr.double_voice))
            self.combo_filter.setCurrentIndex(max(0, self.combo_filter.findData(tr.special_filter)))
            self._sync_labels_and_preset(tr)
        finally:
            self._updating = False

    def reset_sliders(self) -> None:
        self.set_transform(VoiceTransform())
        self._notify_live_test()

    def _sync_labels_and_preset(self, tr: VoiceTransform) -> None:
        self.lb_pitch.setText(f"{tr.pitch_semitones:+.1f} dt" if tr.pitch_semitones else "0.0 dt")
        self.lb_formant.setText(f"{tr.formant_ratio:.2f}")
        self.lb_speed.setText(f"{tr.speed:.2f}×")
        self.lb_expr.setText(f"{tr.pitch_range:.2f}")
        self.lb_bass.setText(f"{tr.bass_db:+.1f} dB" if tr.bass_db else "0.0 dB")
        self.lb_treble.setText(f"{tr.treble_db:+.1f} dB" if tr.treble_db else "0.0 dB")
        self.lb_breath.setText(f"{tr.breathiness} %")
        self.lb_grit.setText(f"{tr.grit} %")
        self.lb_reverb.setText(f"{tr.reverb} %")
        self.lb_echo.setText(f"{tr.echo} %")
        self.lb_double.setText(f"{tr.double_voice} %")
        preset = tr.preset_name()
        idx = self.combo_preset.findData(preset)
        if idx >= 0 and self.combo_preset.currentIndex() != idx:
            self.combo_preset.blockSignals(True)
            self.combo_preset.setCurrentIndex(idx)
            self.combo_preset.blockSignals(False)

    def _notify_live_test(self) -> None:
        if self._tester and self._tester.isRunning():
            self._tester.update_fx(self.current_transform().to_dict(), self.config.get("humanize", "off"))

    def _on_any_control_changed(self, *_args) -> None:
        if self._updating:
            return
        self._sync_labels_and_preset(self.current_transform())
        if self._tester and self._tester.isRunning() and not self._fx_debounce.isActive():
            self._fx_debounce.start()

    def _on_preset_changed(self, _index: int) -> None:
        if self._updating:
            return
        preset = self.combo_preset.currentData()
        if preset and preset != CUSTOM_PRESET_LABEL:
            self.set_transform(VoiceTransform.from_preset(preset))
            if self._tester and self._tester.isRunning() and not self._fx_debounce.isActive():
                self._fx_debounce.start()

    # ── Saved voices actions ─────────────────────────────────────────────────
    def _on_saved_selected(self, _index: int) -> None:
        pid = self.combo_saved.currentData() or ""
        if not pid:
            self.name_edit.clear()
            return
        prof = next((p for p in self.config.voice_profiles() if p.get("id") == pid), None)
        if not prof:
            return
        self.name_edit.setText(prof.get("name", ""))
        base_id = prof.get("base_voice_id", "")
        idx = self.combo_base.findData(base_id)
        if idx >= 0:
            self.combo_base.setCurrentIndex(idx)
        self.set_transform(prof.get("voice_fx"))
        self._notify_live_test()

    def _save_as_new_voice(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.information(self, "Nom requis", "Entrez un nom pour votre nouvelle voix (ex. Lunia - Enfant).")
            self.name_edit.setFocus()
            return
        base_id = self.combo_base.currentData() or ""
        base_voice = self.catalog.get(base_id)
        if not base_voice:
            QMessageBox.warning(self, "Voix de base", "Choisissez d'abord une voix de base valide.")
            return
        pid = self.combo_saved.currentData() or self._new_profile_id(name)
        if not pid:
            return
        if any(v.get("id") != pid and v.get("name", "").casefold() == name.casefold()
               for v in self.config.voice_profiles()):
            QMessageBox.warning(self, "Nom déjà utilisé", "Choisissez un autre nom pour cette voix.")
            return
        profile = {
            "id": pid,
            "name": name,
            "engine": base_voice.get("engine", ""),
            "base_voice_id": base_id,
            "language": base_voice.get("language", self.language),
            "gender": base_voice.get("gender", ""),
            "voice_fx": self.current_transform().to_dict(),
            "humanize": self.config.get("humanize", "off"),
            "is_studio": True,
        }
        self.config.save_voice_profile(profile)
        self.catalog.refresh()
        self._populate_saved(pid)
        self.voices_changed.emit()
        self.status_lbl.setText(f"Voix « ★ {name} » sauvegardée ! Elle est maintenant disponible pour tous vos personnages.")

    def _new_profile_id(self, name: str) -> str:
        pid = f"STUDIO::{_safe_slug(name)}"
        if any(p.get("id") == pid or p.get("name", "").casefold() == name.casefold()
               for p in self.config.voice_profiles()):
            QMessageBox.warning(self, "Nom déjà utilisé", "Choisissez un autre nom pour cette voix.")
            return ""
        return pid

    def _duplicate_voice(self) -> None:
        pid = self.combo_saved.currentData() or ""
        if not pid:
            QMessageBox.information(self, "Dupliquer", "Sélectionnez d'abord une voix sauvegardée à dupliquer.")
            return
        prof = next((p for p in self.config.voice_profiles() if p.get("id") == pid), None)
        if not prof:
            return
        new_name, ok = QInputDialog.getText(
            self, "Dupliquer la voix", "Nom de la copie :", text=f"{prof.get('name', 'Voix')} (copie)"
        )
        new_name = new_name.strip()
        if not ok or not new_name:
            return
        new_id = self._new_profile_id(new_name)
        if not new_id:
            return
        copy_prof = {**prof, "id": new_id, "name": new_name}
        self.config.save_voice_profile(copy_prof)
        self.catalog.refresh()
        self._populate_saved(new_id)
        self.name_edit.setText(new_name)
        self.voices_changed.emit()
        self.status_lbl.setText(f"Voix dupliquée : « ★ {new_name} ».")

    def _delete_voice(self) -> None:
        pid = self.combo_saved.currentData() or ""
        if not pid:
            QMessageBox.information(self, "Supprimer", "Sélectionnez d'abord une voix sauvegardée à supprimer.")
            return
        label = self.combo_saved.currentText()
        if QMessageBox.question(self, "Supprimer la voix", f"Supprimer définitivement « {label} » ?") != QMessageBox.Yes:
            return
        self.config.delete_voice_profile(pid)
        self.catalog.refresh()
        self._populate_saved()
        self.name_edit.clear()
        self.voices_changed.emit()
        self.status_lbl.setText("Voix personnalisée supprimée.")

    def _record_from_mic(self) -> None:
        dlg = VoiceRecorderDialog(self, self.config, language=self.language)
        if dlg.exec() and dlg.saved_voice:
            self.catalog.refresh()
            self._populate_voices(dlg.saved_voice["id"])
            self.voices_changed.emit()
            self.status_lbl.setText(f"Voix enregistrée au micro : « {dlg.saved_voice['name']} » sélectionnée.")

    def _import_audio_clip(self) -> None:
        audio_path, _ = QFileDialog.getOpenFileName(
            self, "Importer un fichier audio (.wav ou .mp3)", "",
            "Fichiers audio (*.wav *.mp3 *.flac *.ogg);;Tous les fichiers (*.*)",
        )
        if not audio_path:
            return
        engine_label, ok = QInputDialog.getItem(
            self, "Moteur de clonage local", "Moteur hors ligne :",
            ["Pocket TTS (processeur)", "Qwen3-TTS Base (NVIDIA)"], preferred_clone_index(), False,
        )
        if not ok:
            return
        engine = "pocket" if engine_label.startswith("Pocket") else "qwen_clone"
        name, ok = QInputDialog.getText(self, "Nom de l'extrait vocal", "Nom :", text=Path(audio_path).stem)
        name = name.strip()
        if not ok or not name:
            return
        paths.RECORDED_VOICES_DIR.mkdir(parents=True, exist_ok=True)
        dest = paths.RECORDED_VOICES_DIR / f"{_safe_slug(name)}.wav"
        try:
            convert_to_reference_wav(Path(audio_path), dest)
        except Exception as exc:
            QMessageBox.warning(self, "Import impossible", f"Impossible de convertir ce fichier audio :\n{exc}")
            return
        portable = paths.to_portable(dest)
        prefix = "POCKET" if engine == "pocket" else "QWEN_CLONE"
        vid = f"{prefix}::{_safe_slug(name)}"
        voices = [v for v in self.config.custom_voices(engine) if v.get("id") != vid]
        voices.append({
            "id": vid, "name": name, "engine": engine, "language": self.language,
            "gender": "", "prompt": portable, "speaker_wav": portable, "is_custom": True,
        })
        self.config.data["custom_voices"][engine] = voices
        self.config.save()
        self.catalog.refresh()
        self._populate_voices(vid)
        self.voices_changed.emit()
        self.status_lbl.setText(f"Fichier audio « {name} » converti en WAV et sélectionné comme voix de base.")

    # ── Live test ────────────────────────────────────────────────────────────
    def _toggle_test(self) -> None:
        if self._tester and self._tester.isRunning():
            self._tester.cancel()
            self._tester.wait(1000)
            self.btn_test.setText("Tester la voix")
            self.status_lbl.setText("Test annulé.")
            return
        voice = self.catalog.get(self.combo_base.currentData() or "")
        if not voice or not self.catalog.is_usable(voice):
            QMessageBox.information(self, "Tester la voix", "Cette voix de base n'est pas encore installée.")
            return
        text = self.test_edit.text().strip() or TEST_SENTENCE
        volume = int(self.config.get("volume", 95)) / 100.0
        worker = VoiceTestWorker(
            voice, speed=1.0, volume=volume, text=text,
            voice_fx=self.current_transform().to_dict(),
            humanize=self.config.get("humanize", "off"),
            loop=True,
        )
        worker.status.connect(self.status_lbl.setText)
        worker.done.connect(self._on_test_done)
        worker.failed.connect(self._on_test_failed)
        self._tester = worker
        self.btn_test.setText("Arrêter le test")
        self.status_lbl.setText("Génération et application des effets…")
        worker.start()

    def _on_test_done(self, msg: str) -> None:
        self.btn_test.setText("Tester la voix")
        self.status_lbl.setText(msg)

    def _on_test_failed(self, msg: str) -> None:
        self.btn_test.setText("Tester la voix")
        self.status_lbl.setText(msg)
        QMessageBox.warning(self, "Test impossible", msg)

    def done(self, result: int) -> None:
        # The Close button and Escape both go through done(), unlike closeEvent.
        self._fx_debounce.stop()
        self._design_player.stop()
        if self._tester and self._tester.isRunning():
            self._tester.cancel()
        for worker in (self._tester, self._design_worker):
            if worker and worker.isRunning():
                self.status_lbl.setText("Fermeture à la fin du calcul vocal en cours…")
                QTimer.singleShot(100, self, lambda: self.done(result))
                return
        super().done(result)
