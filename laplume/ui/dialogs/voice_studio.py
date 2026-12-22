"""« Studio Vocal » : full voice creation and modification studio with sliders, presets & custom voices."""
from __future__ import annotations

import random
import re
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from laplume.storage import paths
from laplume.storage.config import Config
from laplume.tts.base import trim_silence
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.emergency import stop_everything
from laplume.tts.player import AudioPlayer
from laplume.tts.voice_design import (
    QWEN_DESIGN_ENGINE, VOICE_AGES, VOICE_MOODS, VOICE_TEXTURES, VOICE_TONES, VOICE_TYPES,
    VoiceDesignWorker, build_voice_description, build_voice_prompt,
)
from laplume.tts.voice_fx import (
    CUSTOM_PRESET_LABEL, SPECIAL_FILTERS, STUDIO_PRESETS, VOLUME_RANGE, VoiceTransform,
)
from laplume.tts.voice_test import TEST_SENTENCE, VoiceTestWorker, retire

from laplume.ui.widgets.clone_engine_combo import CloneEngineCombo, ask_clone_engine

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

    PLAYS_VOICES = True
    HELP_TOPIC = "creer"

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
        self._designs: list = []
        self._design_info: dict = {}
        self._auto_description = ""
        self._design_player = AudioPlayer()
        self._fx_debounce = QTimer(self)
        self._fx_debounce.setSingleShot(True)
        self._fx_debounce.setInterval(60)
        self._fx_debounce.timeout.connect(self._notify_live_test)

        self.tabs = QTabWidget()
        self.body.addWidget(self.tabs, 1)

        # ── Tab 1 : Modifier / Cloner une voix ───────────────────────────────
        tab_mod = QWidget()
        tab_mod.setObjectName("TabInner")
        mod_layout = QVBoxLayout(tab_mod)
        mod_layout.setContentsMargins(6, 8, 6, 6)
        mod_layout.setSpacing(8)

        # ── 1. Saved Studio voices + Base voice selection ────────────────────
        top_box = QGroupBox("Voix de base && Voix personnalisées")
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
        btn_record_mic = QPushButton("Enregistrer (micro / PC)…")
        btn_record_mic.setToolTip("Enregistrer 15–30 s de voix depuis un micro ou le son du PC (Discord, navigateur…) pour Pocket TTS / Qwen3-TTS Base")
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

        self.combo_read_engine = CloneEngineCombo()
        self.combo_read_engine.activated.connect(self._change_read_engine)
        self.lbl_read_engine = QLabel("")
        self.lbl_read_engine.setObjectName("Muted")
        self.lbl_read_engine.setWordWrap(True)
        self.combo_base.currentIndexChanged.connect(self._sync_read_engine)
        self.combo_base.currentIndexChanged.connect(self._retest)
        top_grid.addWidget(QLabel("Moteur de lecture :"), 2, 0)
        top_grid.addWidget(self.combo_read_engine, 2, 1)
        top_grid.addWidget(self.lbl_read_engine, 2, 2, 1, 2)

        top_grid.addWidget(QLabel("Préréglage rapide :"), 3, 0)
        top_grid.addWidget(self.combo_preset, 3, 1, 1, 2)
        top_grid.addWidget(btn_reset, 3, 3)

        mod_layout.addWidget(top_box)

        # ── 2. Scrollable 3-category slider panels ───────────────────────────
        scroll_inner = QWidget()
        scroll_inner.setObjectName("TabInner")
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
        self.sl_volume, self.lb_volume = self._add_slider(
            grid_id, 4, "Volume de la voix", *VOLUME_RANGE, 100, "100 %",
            "Volume de cette voix par rapport aux autres (10 % à 200 %). Double-clic = 100 %.")
        scroll_layout.addWidget(grp_id)

        # Category B: Texture & Couleur sonore
        grp_tex = QGroupBox("B. Texture && Couleur sonore")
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
        grp_fx = QGroupBox("C. Espace && Effets spéciaux")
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

        # Outside the scrolling tabs, so that it can always be seen.
        self.progress = QProgressBar()
        self.progress.setObjectName("Loading")
        self.progress.setRange(0, 100)
        self.progress.hide()
        self.body.addWidget(self.progress)
        self._progress_label, self._progress_start, self._progress_expected = "", 0.0, 30.0
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._progress_timer.timeout.connect(self._tick_progress)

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
        tab.setObjectName("TabInner")
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 10, 8, 8)
        layout.setSpacing(10)

        info = QLabel(
            "1. Qwen3-TTS VoiceDesign crée un échantillon de voix à partir de votre description.  "
            "2. Vous l'enregistrez, puis le moteur de lecture choisi en bas imite cet échantillon "
            "pour lire vos livres."
        )
        info.setWordWrap(True)
        info.setObjectName("Muted")
        layout.addWidget(info)

        # Quick selectors: Type / Âge / Tonalité
        sel_box = QGroupBox("Caractéristiques rapides")
        sel_grid = QGridLayout(sel_box)
        self.combo_ai_type = QComboBox()
        self.combo_ai_type.addItems(list(VOICE_TYPES))
        self.combo_ai_age = QComboBox()
        self.combo_ai_age.addItems(list(VOICE_AGES))
        self.combo_ai_tone = QComboBox()
        self.combo_ai_tone.addItems(list(VOICE_TONES))
        self.combo_ai_texture = QComboBox()
        self.combo_ai_texture.addItems(list(VOICE_TEXTURES))
        self.combo_ai_mood = QComboBox()
        self.combo_ai_mood.addItems(list(VOICE_MOODS))
        for cb in self._ai_selectors():
            cb.currentIndexChanged.connect(self._sync_ai_description)

        sel_grid.addWidget(QLabel("Type de voix :"), 0, 0)
        sel_grid.addWidget(self.combo_ai_type, 0, 1)
        sel_grid.addWidget(QLabel("Âge apparent :"), 0, 2)
        sel_grid.addWidget(self.combo_ai_age, 0, 3)
        sel_grid.addWidget(QLabel("Tonalité :"), 0, 4)
        sel_grid.addWidget(self.combo_ai_tone, 0, 5)
        sel_grid.addWidget(QLabel("Timbre :"), 1, 0)
        sel_grid.addWidget(self.combo_ai_texture, 1, 1)
        sel_grid.addWidget(QLabel("Caractère :"), 1, 2)
        sel_grid.addWidget(self.combo_ai_mood, 1, 3)
        layout.addWidget(sel_box)

        layout.addWidget(QLabel("Description (vos ajouts complètent les choix ci-dessus ; type « Libre » : seul ce texte compte) :"))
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

        seed_row = QHBoxLayout()
        self.spin_variants = QSpinBox()
        self.spin_variants.setRange(1, 4)
        self.spin_variants.setValue(3)
        self.spin_variants.setToolTip("Nombre de voix différentes créées en une fois avec la même description")
        self.spin_seed = QSpinBox()
        self.spin_seed.setRange(0, 999_999)
        self.spin_seed.setValue(random.randrange(1_000_000))
        self.spin_seed.setToolTip("Même graine, même description et même nombre de variantes : mêmes voix")
        self.chk_new_seed = QCheckBox("Nouvelle graine à chaque création")
        self.chk_new_seed.setChecked(True)
        self.combo_variant = QComboBox()
        self.combo_variant.setMinimumWidth(130)
        self.combo_variant.setEnabled(False)
        self.combo_variant.activated.connect(self._choose_variant)
        for widget in (QLabel("Variantes :"), self.spin_variants, QLabel("Graine :"), self.spin_seed,
                       self.chk_new_seed):
            seed_row.addWidget(widget)
        seed_row.addStretch()
        seed_row.addWidget(QLabel("Voix choisie :"))
        seed_row.addWidget(self.combo_variant)
        layout.addLayout(seed_row)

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

        save_box = QGroupBox("Enregistrer la voix générée dans La Plume Lumineuse")
        save_grid = QGridLayout(save_box)
        self.ai_name_edit = QLineEdit()
        self.ai_name_edit.setPlaceholderText("Nom de la voix (ex. Narrateur Chaleureux, Ado Kael)…")
        self.combo_ai_target = CloneEngineCombo()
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
        save_grid.addWidget(QLabel("Moteur de lecture :"), 0, 2)
        save_grid.addWidget(self.combo_ai_target, 0, 3)
        save_grid.addWidget(QLabel("Dossier :"), 1, 0)
        save_grid.addWidget(self.ai_dir_edit, 1, 1, 1, 2)
        save_grid.addWidget(btn_ai_dir, 1, 3)
        save_grid.addWidget(self.btn_ai_save, 2, 0, 1, 4)
        layout.addWidget(save_box)
        layout.addStretch()
        return tab

    def _ai_selectors(self) -> tuple[QComboBox, ...]:
        return (self.combo_ai_type, self.combo_ai_age, self.combo_ai_tone, self.combo_ai_texture,
                self.combo_ai_mood)

    def _sync_ai_description(self) -> None:
        """Follow the choices, unless the user wrote a description of their own."""
        if self.ai_desc_edit.toPlainText().strip() not in ("", self._auto_description):
            return
        self._auto_description = build_voice_description(*(cb.currentText() for cb in self._ai_selectors()))
        self.ai_desc_edit.setPlainText(self._auto_description)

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
        if self.chk_new_seed.isChecked() and self._designs:
            self.spin_seed.setValue(random.randrange(1_000_000))
        seed, count = self.spin_seed.value(), self.spin_variants.value()
        prompt = build_voice_prompt(*(cb.currentText() for cb in self._ai_selectors()), instruct)
        self._design_info = {"prompt": prompt, "seed": seed, "variants": count}
        self.combo_variant.setEnabled(False)
        self.btn_ai_generate.setEnabled(False)
        self.btn_ai_play.setEnabled(False)
        self.btn_ai_export.setEnabled(False)
        self.btn_ai_save.setEnabled(False)
        self._set_ai_ready_highlight(False)
        self._start_progress("Création de la voix", float(self.config.get("voice_design_seconds", 0) or 45))
        self.status_lbl.setText("Génération de la voix IA en cours (Qwen3-TTS VoiceDesign)…")
        worker = VoiceDesignWorker(text, prompt, language="French", seed=seed, count=count)
        worker.status.connect(self.status_lbl.setText)
        worker.ready.connect(self._on_ai_design_ready)
        worker.failed.connect(self._on_ai_design_failed)
        self._design_worker = worker
        worker.start()

    def _start_progress(self, label: str, expected_seconds: float) -> None:
        """Loading bar based on the time the same work took before (engines report no progress)."""
        self._progress_label = label
        self._progress_start = time.monotonic()
        self._progress_expected = max(1.0, expected_seconds)
        self._tick_progress()
        self.progress.show()
        self._progress_timer.start()

    def _tick_progress(self) -> None:
        elapsed = time.monotonic() - self._progress_start
        # Slows down near the end instead of announcing a voice that is not ready.
        ratio = elapsed / self._progress_expected
        self.progress.setValue(int(100 * (0.9 * ratio if ratio < 1 else 1 - 0.1 / ratio)))
        self.progress.setFormat(f"{self._progress_label}… environ %p % ({int(elapsed)} s)")

    def _stop_progress(self) -> float:
        """Hide the bar; returns the elapsed seconds."""
        self._progress_timer.stop()
        self.progress.hide()
        return time.monotonic() - self._progress_start

    def _set_ai_ready_highlight(self, ready: bool) -> None:
        style = (
            "QPushButton { background-color: #16a34a; color: #ffffff; font-weight: 700; "
            "border: 2px solid #4ade80; border-radius: 6px; padding: 6px 12px; }"
            "QPushButton:hover { background-color: #15803d; }"
        ) if ready else ""
        self.btn_ai_play.setStyleSheet(style)
        self.btn_ai_save.setStyleSheet(style)

    def _on_ai_design_ready(self, designs: list) -> None:
        self.config.set("voice_design_seconds", round(self._stop_progress(), 1))
        self.progress.setValue(100)
        self.progress.setFormat("Voix prête ! 100 %")
        self.progress.show()
        self._designs = designs
        self.combo_variant.clear()
        self.combo_variant.addItems([f"Voix {i + 1} / {len(designs)}" for i in range(len(designs))])
        self.combo_variant.setEnabled(len(designs) > 1)
        self.btn_ai_generate.setEnabled(True)
        self.btn_ai_play.setEnabled(True)
        self.btn_ai_export.setEnabled(True)
        self.btn_ai_save.setEnabled(True)
        self._set_ai_ready_highlight(True)
        self.status_lbl.setText(f"{len(designs)} voix créée(s) avec la graine {self._design_info.get('seed', 0)}. "
                                "Changez de « Voix choisie » pour les comparer, puis enregistrez votre préférée.")
        self._choose_variant(0)

    def _choose_variant(self, index: int) -> None:
        """Select one of the created voices and play it."""
        if 0 <= index < len(self._designs):
            audio, sr = self._designs[index]
            self._design_audio, self._design_sr = np.asarray(audio, dtype=np.float32), int(sr)
            self._play_ai_preview()

    def _on_ai_design_failed(self, msg: str) -> None:
        self._stop_progress()
        self._set_ai_ready_highlight(False)
        self.btn_ai_generate.setEnabled(True)
        for widget in (self.btn_ai_play, self.btn_ai_export, self.btn_ai_save):
            widget.setEnabled(bool(self._designs))          # the previous voices are still there
        self.combo_variant.setEnabled(len(self._designs) > 1)
        self.status_lbl.setText(msg)
        QMessageBox.warning(self, "Création IA impossible", msg)

    def _play_ai_preview(self) -> None:
        if self._design_audio is None or len(self._design_audio) == 0:
            return
        stop_everything()
        self._design_player.start(self._design_audio.copy(), self._design_sr)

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
            "design": {**self._design_info, "variant": self.combo_variant.currentIndex() + 1},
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
        self._sync_read_engine()

    def _sync_read_engine(self, _index: int = 0) -> None:
        """Only a recorded, imported or AI-made voice can move to another engine."""
        voice = self.catalog.get(self.combo_base.currentData() or "") or {}
        cloned = bool(voice.get("is_custom") and voice.get("speaker_wav"))
        index = self.combo_read_engine.findData(voice.get("engine")) if cloned else -1
        self.combo_read_engine.setEnabled(cloned)
        self.combo_read_engine.setCurrentIndex(index)
        problem = index >= 0 and not self.combo_read_engine.model().item(index).isEnabled()
        self.lbl_read_engine.setText("Ce moteur ne peut pas lire cette voix : choisissez-en un autre." if problem
                                     else "" if cloned else "Fixe pour les voix intégrées")

    def _change_read_engine(self, _index: int) -> None:
        voice_id, engine = self.combo_base.currentData() or "", self.combo_read_engine.currentData() or ""
        if not engine or (self.catalog.get(voice_id) or {}).get("engine") == engine:
            return
        self.config.set_voice_engine(voice_id, engine)
        self.catalog.refresh()
        self._populate_voices(voice_id)
        self.voices_changed.emit()
        self.status_lbl.setText(f"Cette voix sera lue par {self.combo_read_engine.currentText()}.")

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
            volume_pct=self.sl_volume.value(),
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
            self.sl_volume.setValue(tr.volume_pct)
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
        self.lb_volume.setText(f"{tr.volume_pct} %")
        self.lb_bass.setText(f"{tr.bass_db:+.1f} dB" if tr.bass_db else "0.0 dB")
        self.lb_treble.setText(f"{tr.treble_db:+.1f} dB" if tr.treble_db else "0.0 dB")
        self.lb_breath.setText(f"{tr.breathiness} %")
        self.lb_grit.setText(f"{tr.grit} %")
        self.lb_reverb.setText(f"{tr.reverb} %")
        self.lb_echo.setText(f"{tr.echo} %")
        self.lb_double.setText(f"{tr.double_voice} %")
        preset = VoiceTransform.from_dict({**tr.to_dict(), "volume_pct": 100}).preset_name()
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
            fx = VoiceTransform.from_preset(preset)
            fx.volume_pct = self.sl_volume.value()    # an effect does not change the chosen volume
            self.set_transform(fx)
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
            self.status_lbl.setText(f"Voix enregistrée : « {dlg.saved_voice['name']} » sélectionnée.")

    def _import_audio_clip(self) -> None:
        audio_path, _ = QFileDialog.getOpenFileName(
            self, "Importer un fichier audio (.wav ou .mp3)", "",
            "Fichiers audio (*.wav *.mp3 *.flac *.ogg);;Tous les fichiers (*.*)",
        )
        if not audio_path:
            return
        engine = ask_clone_engine(self)
        if not engine:
            return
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
            retire(self._tester)
            self._tester = None
            self._stop_progress()
            self.btn_test.setText("Tester la voix")
            self.status_lbl.setText("Test annulé.")
            return
        voice = self.catalog.get(self.combo_base.currentData() or "")
        if not voice or not self.catalog.is_usable(voice):
            QMessageBox.information(self, "Tester la voix", "Cette voix de base n'est pas encore installée.")
            return
        text = self.test_edit.text().strip() or TEST_SENTENCE
        stop_everything()                       # never two voices together
        volume = int(self.config.get("volume", 95)) / 100.0
        worker = VoiceTestWorker(
            voice, speed=1.0, volume=volume, text=text,
            voice_fx=self.current_transform().to_dict(),
            humanize=self.config.get("humanize", "off"),
            loop=True, harmonize=bool(self.config.get("harmonize", True)),
        )
        worker.status.connect(self._on_test_status)
        worker.done.connect(self._on_test_done)
        worker.failed.connect(self._on_test_failed)
        self._tester = worker
        self.btn_test.setText("Arrêter le test")
        self.status_lbl.setText("Génération et application des effets…")
        self._start_progress("Préparation de la voix", 25 if self.catalog.is_slow(voice["id"]) else 6)
        worker.start()

    def _retest(self, _index: int = 0) -> None:
        """Another base voice while a test is playing: test that one instead."""
        if self._tester and self._tester.isRunning():
            self._toggle_test()
            self._toggle_test()

    def _on_test_status(self, msg: str) -> None:
        self.status_lbl.setText(msg)
        if msg.startswith("Lecture"):       # generated: the voice is now playing
            self._stop_progress()

    def _on_test_done(self, msg: str) -> None:
        self._stop_progress()
        self.btn_test.setText("Tester la voix")
        self.status_lbl.setText(msg)

    def _on_test_failed(self, msg: str) -> None:
        self._stop_progress()
        self.btn_test.setText("Tester la voix")
        self.status_lbl.setText(msg)
        QMessageBox.warning(self, "Test impossible", msg)

    def done(self, result: int) -> None:
        # The Close button and Escape both go through done(), unlike closeEvent.
        self._fx_debounce.stop()
        self._design_player.stop()
        retire(self._tester)
        self._tester = None
        if self._design_worker and self._design_worker.isRunning():
            self.status_lbl.setText("Fermeture à la fin de la création de la voix…")
            QTimer.singleShot(100, self, lambda: self.done(result))
            return
        self._progress_timer.stop()
        super().done(result)
