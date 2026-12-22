"""Right panel (hidden by default): four tabs — Voix · Lecture · Affichage · Système.

The Voix tab follows the order in which voices are used: who reads, the
characters, how the voice sounds, then creating and managing voices.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from laplume.tts.base import all_engines
from laplume.tts.catalog import LANGUAGES
from laplume.tts.player import output_devices
from laplume.tts.voice_fx import HUMANIZE_LEVELS
from laplume.ui import theme

from .voice_fx_editor import VoiceFxEditor

AUTOMATIC = ""


def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    label.setObjectName("SectionLabel")
    return label


class _Card(QFrame):
    """Rounded card with an icon + title header; a *collapsible* one starts closed."""

    def __init__(self, title: str, icon: str, widgets: list[QWidget], collapsible: bool = False) -> None:
        super().__init__()
        self.setObjectName("Card")
        s = theme.SPACE
        layout = QVBoxLayout(self)
        layout.setContentsMargins(s["l"], s["l"], s["l"], s["l"])
        layout.setSpacing(s["s"])
        header = QHBoxLayout()
        header.setSpacing(s["s"])
        self._icon, self._icon_name = QLabel(), icon
        header.addWidget(self._icon)
        label = QLabel(title)
        label.setObjectName("CardTitle")
        header.addWidget(label, 1)
        layout.addLayout(header)
        content = QWidget()
        content.setObjectName("TabInner")
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(s["s"])
        for widget in widgets:
            inner.addWidget(widget)
        layout.addWidget(content)
        if collapsible:
            self.toggle = QPushButton("Ouvrir")
            self.toggle.setCheckable(True)
            self.toggle.setAccessibleName(f"Ouvrir ou fermer : {title}")
            self.toggle.toggled.connect(content.setVisible)
            self.toggle.toggled.connect(lambda on: self.toggle.setText("Fermer" if on else "Ouvrir"))
            header.addWidget(self.toggle)
            content.hide()
        theme.manager().changed.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        self._icon.setPixmap(theme.manager().icon(self._icon_name, "accent", 18).pixmap(18, 18))


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Muted")
    label.setWordWrap(True)
    return label


def _combo() -> QComboBox:
    """Responsive QComboBox that never forces horizontal overflow inside the sidebar."""
    cb = QComboBox()
    cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    cb.setMinimumContentsLength(10)
    cb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return cb


class SettingsPanel(QWidget):
    """All settings; emits one signal per change."""

    voice_changed = Signal(str)
    language_changed = Signal(str)
    male_voice_changed = Signal(str)
    female_voice_changed = Signal(str)
    voice_fx_changed = Signal(dict)
    humanize_changed = Signal(str)
    profile_applied = Signal(dict)
    save_profile_requested = Signal(str)
    rename_profile_requested = Signal(str, str)
    delete_profile_requested = Signal(str)
    test_voice_requested = Signal()
    cancel_test_requested = Signal()
    manage_voices_requested = Signal()
    voice_studio_requested = Signal()
    characters_requested = Signal()
    harmonize_toggled = Signal(bool)
    emotion_toggled = Signal(bool)
    cinematic_toggled = Signal(bool)
    live_reading_requested = Signal()
    theme_changed = Signal(str)
    custom_color_changed = Signal(str, str)
    font_size_changed = Signal(int)
    dyslexia_toggled = Signal(bool)
    reset_requested = Signal()
    update_requested = Signal()
    output_changed = Signal(str)
    models_dir_changed = Signal(str)
    engines_dir_changed = Signal(str)

    WIDTH = 400

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._voices: list[dict] = []
        self._testing = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        for title, cards in (("Voix", self._voice_tab()), ("Lecture", self._reading_tab()),
                             ("Affichage", self._appearance_tab()), ("Système", self._system_tab())):
            self.tabs.addTab(self._page(cards), title)
        layout.addWidget(self.tabs)

    @staticmethod
    def _page(cards: list[QFrame]) -> QScrollArea:
        inner = QWidget()
        inner.setObjectName("TabInner")
        inner.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        column = QVBoxLayout(inner)
        column.setContentsMargins(0, theme.SPACE["s"], theme.SPACE["s"], 0)
        column.setSpacing(theme.SPACE["m"])
        for card in cards:
            card.setMinimumWidth(0)
            column.addWidget(card)
        column.addStretch()
        area = QScrollArea()
        area.setWidget(inner)
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        return area

    # ── Tabs ─────────────────────────────────────────────────────────────────
    def _voice_tab(self) -> list[QFrame]:
        self.combo_language = _combo()
        for name, code in LANGUAGES:
            self.combo_language.addItem(name, code)
        self.combo_language.currentIndexChanged.connect(
            lambda _: self.language_changed.emit(self.combo_language.currentData()))
        self.combo_engine = _combo()
        self.combo_engine.currentIndexChanged.connect(lambda _: self._fill_voice_combo())
        self.combo_voice = _combo()
        self.combo_voice.currentIndexChanged.connect(self._on_voice)
        self.btn_test = QPushButton("Tester la voix")
        self.btn_test.clicked.connect(self._on_test)
        self.voice_fx_editor = VoiceFxEditor(compact=True)
        self.voice_fx_editor.changed.connect(self.voice_fx_changed.emit)
        self.voice_fx_editor.profile_applied.connect(self.profile_applied.emit)
        self.voice_fx_editor.save_profile_requested.connect(self.save_profile_requested.emit)
        self.voice_fx_editor.rename_profile_requested.connect(self.rename_profile_requested.emit)
        self.voice_fx_editor.delete_profile_requested.connect(self.delete_profile_requested.emit)
        self.combo_humanize = _combo()
        for label, code in HUMANIZE_LEVELS:
            self.combo_humanize.addItem(label, code)
        self.combo_humanize.currentIndexChanged.connect(
            lambda _: self.humanize_changed.emit(self.combo_humanize.currentData() or "off"))
        self.combo_male, self.combo_female = _combo(), _combo()
        self.combo_male.currentIndexChanged.connect(
            lambda _: self.male_voice_changed.emit(self.combo_male.currentData() or ""))
        self.combo_female.currentIndexChanged.connect(
            lambda _: self.female_voice_changed.emit(self.combo_female.currentData() or ""))
        manage = QPushButton("Gérer les voix…")
        manage.clicked.connect(self.manage_voices_requested.emit)
        btn_studio = QPushButton("Studio Vocal…")
        btn_studio.setObjectName("Primary")
        btn_studio.setToolTip("Ouvrir le Studio complet de création et modification de voix")
        btn_studio.clicked.connect(self.voice_studio_requested.emit)
        self.status = _hint("")
        self.status.hide()
        self.chk_harmonize = QCheckBox("Harmoniser les volumes")
        self.chk_harmonize.setToolTip("Remonte les voix faibles et baisse les voix trop fortes")
        self.chk_harmonize.toggled.connect(self.harmonize_toggled)
        btn_characters = QPushButton("Fiche personnages…")
        btn_characters.setToolTip("Choisir la voix et le volume de chaque personnage du livre ouvert")
        btn_characters.clicked.connect(self.characters_requested.emit)
        self.btn_live = QPushButton("Lecture vivante IA")
        self.btn_live.setToolTip("Chaque personnage lit ses répliques avec sa voix et son émotion")
        self.btn_live.clicked.connect(self.live_reading_requested.emit)
        self.fx_card = _Card("Modifier le son", "sliders-horizontal", [
            _hint("S'applique à la voix principale."), self.voice_fx_editor,
            _section("Humaniser les voix"), self.combo_humanize,
            _hint("Micro-variations et respirations douces sur les longues phrases.")], collapsible=True)
        return [
            _Card("Voix qui lit", "audio-lines", [
                _section("Langue"), self.combo_language, _section("Moteur"), self.combo_engine,
                _section("Voix principale"), self.combo_voice, self.btn_test, self.status,
                self.chk_harmonize, _hint("Toutes les voix au même niveau : ni trop fortes, ni trop faibles.")]),
            _Card("Personnages", "users", [
                _hint("Voix par défaut des répliques, détectées dans le texte (« dit-il », « dit-elle »)."),
                QLabel("Voix homme"), self.combo_male, QLabel("Voix femme"), self.combo_female,
                btn_characters, self.btn_live]),
            self.fx_card,
            _Card("Créer et gérer mes voix", "mic", [
                _hint("Studio : créer, enregistrer ou cloner une voix. Gérer : installer, importer, partager."),
                btn_studio, manage]),
        ]

    def _reading_tab(self) -> list[QFrame]:
        self.chk_emotion = QCheckBox("Intonations émotionnelles")
        self.chk_emotion.toggled.connect(self.emotion_toggled)
        self.chk_cinematic = QCheckBox("Lecture cinématique")
        self.chk_cinematic.toggled.connect(self.cinematic_toggled)
        self.combo_output = _combo()
        self.combo_output.addItem("Sortie par défaut de Windows", "")
        for name in output_devices():
            self.combo_output.addItem(name, name)
        self.combo_output.currentIndexChanged.connect(
            lambda _: self.output_changed.emit(self.combo_output.currentData() or ""))
        return [
            _Card("Sortie du son", "volume-2", [
                self.combo_output, _hint("Casque ou haut-parleurs : choisissez où le son est envoyé.")]),
            _Card("Interprétation", "sparkles", [
                self.chk_emotion,
                _hint("La vitesse et le ton suivent l'émotion du passage (colère, peur, joie…)."),
                self.chk_cinematic, _hint("Pauses plus marquées après les phrases dramatiques.")]),
        ]

    def _appearance_tab(self) -> list[QFrame]:
        self.combo_theme = _combo()
        mgr = theme.manager()
        for name in mgr.names:
            bg, accent = mgr.theme_colors(name)
            self.combo_theme.addItem(theme.swatch_icon(bg, accent), name)
        self.combo_theme.currentTextChanged.connect(self.theme_changed)
        colors = QWidget()
        grid_colors = QGridLayout(colors)
        grid_colors.setContentsMargins(0, 0, 0, 0)
        grid_colors.setSpacing(6)
        self.color_buttons: dict[str, QPushButton] = {}
        for idx, (key, label) in enumerate(theme.CUSTOMIZABLE.items()):
            btn = QPushButton(label)
            btn.setToolTip(f"Couleur personnalisée : {label.lower()}")
            btn.clicked.connect(lambda _=False, k=key: self._pick_color(k))
            self.color_buttons[key] = btn
            grid_colors.addWidget(btn, idx // 2, idx % 2)
        self.spin_font = QSpinBox()
        self.spin_font.setRange(12, 40)
        self.spin_font.setSuffix(" px")
        self.spin_font.valueChanged.connect(self.font_size_changed)
        self.chk_dyslexia = QCheckBox("Mode dyslexie")
        self.chk_dyslexia.setToolTip("Utilise la police OpenDyslexic pour faciliter la lecture")
        self.chk_dyslexia.toggled.connect(self.dyslexia_toggled)
        return [
            _Card("Thème et couleurs", "palette", [
                self.combo_theme, _section("Couleurs personnalisées"), colors,
                _hint("Choisir une couleur active le thème « Personnalisé ».")]),
            _Card("Texte", "book-open-text", [
                QLabel("Taille du texte"), self.spin_font, self.chk_dyslexia, _hint("Police OpenDyslexic.")]),
        ]

    def _system_tab(self) -> list[QFrame]:
        reset = QPushButton("Paramètres d'origine")
        reset.setToolTip("Vitesse ×1, volume 95 %, texte 18 px, mode dyslexie désactivé")
        reset.clicked.connect(self.reset_requested.emit)
        btn_update = QPushButton("Mises à jour…")
        btn_update.setToolTip("Télécharger et installer une nouvelle version depuis GitHub")
        btn_update.clicked.connect(self.update_requested.emit)
        models_row, self.lbl_models_dir = self._folder_row(
            "Dossier des modèles de voix", "Modèles Piper & Hugging Face",
            lambda path: self.models_dir_changed.emit(path),
        )
        engines_row, self.lbl_engines_dir = self._folder_row(
            "Dossier des moteurs IA", "Moteurs Pocket TTS & Kyutai",
            lambda path: self.engines_dir_changed.emit(path),
        )
        lbl_engines = QLabel("Moteurs IA (Pocket / Kyutai)")
        lbl_engines.setWordWrap(True)
        return [
            _Card("Dossiers", "folder", [
                QLabel("Modèles de voix"), models_row, self.lbl_models_dir,
                lbl_engines, engines_row, self.lbl_engines_dir]),
            _Card("Maintenance", "rotate-ccw", [reset, btn_update]),
        ]

    def _folder_row(self, dialog_title: str, tooltip: str, on_change) -> tuple[QWidget, QLabel]:
        row_w = QWidget()
        row = QHBoxLayout(row_w)
        row.setContentsMargins(0, 0, 0, 0)
        btn_pick = QPushButton("Choisir…")
        btn_pick.setToolTip(tooltip)
        btn_reset = QPushButton("Défaut")
        btn_reset.setToolTip("Revenir au dossier du logiciel")
        lbl = _hint("Par défaut (dossier du logiciel)")

        def pick() -> None:
            folder = QFileDialog.getExistingDirectory(self, dialog_title)
            if folder:
                lbl.setText(folder)
                on_change(folder)

        def reset() -> None:
            lbl.setText("Par défaut (dossier du logiciel)")
            on_change("")

        btn_pick.clicked.connect(pick)
        btn_reset.clicked.connect(reset)
        row.addWidget(btn_pick, 1)
        row.addWidget(btn_reset)
        return row_w, lbl

    # ── Values ───────────────────────────────────────────────────────────────
    def set_values(self, cfg) -> None:
        """Load the panel from the configuration without emitting signals."""
        for widget, value in ((self.chk_emotion, cfg.get("emotion_mode")),
                              (self.chk_harmonize, cfg.get("harmonize", True)),
                              (self.chk_cinematic, cfg.get("cinematic_mode")),
                              (self.chk_dyslexia, cfg.get("dyslexia_mode"))):
            widget.blockSignals(True)
            widget.setChecked(bool(value))
            widget.blockSignals(False)
        for combo, value in ((self.combo_theme, cfg.get("theme")),):
            combo.blockSignals(True)
            combo.setCurrentText(value)
            combo.blockSignals(False)
        self.combo_language.blockSignals(True)
        index = self.combo_language.findData(cfg.get("ui_language", "fr"))
        self.combo_language.setCurrentIndex(max(0, index))
        self.combo_language.blockSignals(False)
        self.combo_output.blockSignals(True)
        saved = cfg.get("audio_device", "")
        if saved and self.combo_output.findData(saved) < 0:
            self.combo_output.addItem(f"{saved} (débranché)", saved)
        self.combo_output.setCurrentIndex(max(0, self.combo_output.findData(saved)))
        self.combo_output.blockSignals(False)
        self.spin_font.blockSignals(True)
        self.spin_font.setValue(int(cfg.get("font_size", theme.BOOK_SIZE)))
        self.spin_font.blockSignals(False)
        self._custom = dict(cfg.get("custom_colors") or {})
        self._paint_color_buttons()
        self.lbl_models_dir.setText(cfg.get("models_dir") or "Par défaut (dossier du logiciel)")
        self.lbl_engines_dir.setText(cfg.get("engines_dir") or "Par défaut (dossier du logiciel)")
        self.voice_fx_editor.set_value(cfg.get("voice_fx"), emit=False)
        self.voice_fx_editor.set_profiles(cfg.voice_profiles())
        self.combo_humanize.blockSignals(True)
        h_idx = self.combo_humanize.findData(cfg.get("humanize", "off"))
        self.combo_humanize.setCurrentIndex(max(0, h_idx))
        self.combo_humanize.blockSignals(False)

    def set_voices(self, voices: list[dict], selected: str, male: str, female: str) -> None:
        """Fill engine, voice and gender menus."""
        self._voices, self._selected = voices, selected
        engines = [e for e in all_engines() if any(v["engine"] == e.name for v in voices)]
        current = next((v["engine"] for v in voices if v["id"] == selected), engines[0].name if engines else "")
        self.combo_engine.blockSignals(True)
        self.combo_engine.clear()
        for engine in engines:
            self.combo_engine.addItem(engine.label, engine.name)
        self.combo_engine.setCurrentIndex(max(0, self.combo_engine.findData(current)))
        self.combo_engine.blockSignals(False)
        self._fill_voice_combo(emit=False)
        for combo, value in ((self.combo_male, male), (self.combo_female, female)):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Voix principale", AUTOMATIC)
            for voice in voices:
                combo.addItem(self._voice_label(voice), voice["id"])
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.blockSignals(False)

    @staticmethod
    def _voice_label(voice: dict) -> str:
        suffix = " (lente)" if voice.get("slow") else ""
        if voice.get("to_install"):
            suffix += " (à installer)"
        return f"{voice['name']}{suffix}"

    def _fill_voice_combo(self, emit: bool = True) -> None:
        engine = self.combo_engine.currentData()
        self.combo_voice.blockSignals(True)
        self.combo_voice.clear()
        for voice in self._voices:
            if voice["engine"] == engine:
                self.combo_voice.addItem(self._voice_label(voice), voice["id"])
        index = self.combo_voice.findData(getattr(self, "_selected", ""))
        self.combo_voice.setCurrentIndex(max(0, index))
        self.combo_voice.blockSignals(False)
        if emit and self.combo_voice.count():
            self._on_voice(self.combo_voice.currentIndex())

    def _on_voice(self, _index: int) -> None:
        voice_id = self.combo_voice.currentData()
        if voice_id:
            self._selected = voice_id
            self.voice_changed.emit(voice_id)

    def _on_test(self) -> None:
        if self._testing:
            self.cancel_test_requested.emit()
        else:
            self.test_voice_requested.emit()

    def set_testing(self, testing: bool, message: str = "") -> None:
        """Toggle the test button between « Tester la voix » and « Arrêter le test »."""
        self._testing = testing
        self.btn_test.setText("Arrêter le test" if testing else "Tester la voix")
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def set_live_active(self, active: bool) -> None:
        """Label of the live reading button."""
        self.btn_live.setText("Revenir à la lecture simple" if active else "Lecture vivante IA")

    def _pick_color(self, key: str) -> None:
        current = QColor(self._custom.get(key) or theme.manager().token(key))
        color = QColorDialog.getColor(current, self, f"Couleur : {theme.CUSTOMIZABLE[key].lower()}")
        if color.isValid():
            self._custom[key] = color.name()
            self._paint_color_buttons()
            self.combo_theme.blockSignals(True)
            self.combo_theme.setCurrentText(theme.CUSTOM_THEME)
            self.combo_theme.blockSignals(False)
            self.custom_color_changed.emit(key, color.name())

    def _paint_color_buttons(self) -> None:
        for key, btn in self.color_buttons.items():
            color = self._custom.get(key)
            if color:
                text = "#000000" if QColor(color).lightness() > 140 else "#FFFFFF"
                btn.setStyleSheet(f"background: {color}; color: {text};")
            else:
                btn.setStyleSheet("")
