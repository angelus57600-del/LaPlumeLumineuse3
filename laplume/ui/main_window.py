"""Main window: library (left) · reading column (centre) · settings (right,
hidden by default) · reading bar (bottom). Logic lives in the two
controllers; book-related dialogs are opened from ui/book_actions.py."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QColorDialog, QComboBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QProgressBar, QProgressDialog, QPushButton, QToolButton, QVBoxLayout, QWidget)

from laplume import APP_NAME, APP_VERSION, GITHUB_REPO, short_version
from laplume.core.book import LoadedBook
from laplume.core.extraction import FILE_DIALOG_FILTER
from laplume.storage import paths
from laplume.storage.config import Config
from laplume.storage.library import book_status
from laplume.storage.updater import ReleaseInfo, UpdateChecker, UpdateDownloader
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.voice_test import VoiceTestWorker, retire
from laplume.ui import theme
from laplume.ui.book_actions import BookActions
from laplume.ui.dialogs.engine_install import EngineInstallDialog
from laplume.ui.dialogs.help_dialog import HelpDialog
from laplume.tts.base import get_engine
from laplume.tts.emergency import stop_everything
from laplume.tts.isolated import WorkerClient
from laplume.tts.player import current_output_name, set_output_device
from laplume.ui.dialogs.voice_manager import VoiceManagerDialog
from laplume.ui.dialogs.voice_studio import VoiceStudioDialog
from laplume.ui.library_controller import LibraryController
from laplume.ui.reading_controller import PAUSED, PLAYING, PREPARING, ReadingController
from laplume.ui.widgets.book_card import pretty_title
from laplume.ui.widgets.guided_tour import GuidedTour
from laplume.ui.widgets.icon_button import IconButton
from laplume.ui.widgets.library_panel import LibraryPanel
from laplume.ui.widgets.reader_view import ReaderView
from laplume.ui.widgets.settings_panel import SettingsPanel
from laplume.ui.widgets.transport_bar import TransportBar

log = logging.getLogger(__name__)
TEXT_INPUTS = (QLineEdit, QPlainTextEdit, QAbstractSpinBox)


class _KeyFilter(QObject):
    """Space and arrows control reading, except while typing in a field."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt API)
        if event.type() != QEvent.KeyPress:
            return False
        if event.key() == Qt.Key_F12:         # works in every window of the program, even while typing
            if not event.isAutoRepeat():
                self.window.emergency_stop()
            return True
        if not self.window.isActiveWindow():
            return False
        focus = QApplication.focusWidget()
        if isinstance(focus, TEXT_INPUTS) or (isinstance(focus, QComboBox) and focus.view().isVisible()):
            return False
        if event.modifiers() not in (Qt.NoModifier, Qt.KeypadModifier):
            return False
        if QApplication.activeModalWidget() is not None:
            return False
        actions = {Qt.Key_Space: self.window.reading.toggle,
                   Qt.Key_Left: lambda: self.window.open_neighbour(-1),
                   Qt.Key_Right: lambda: self.window.open_neighbour(1)}
        action = actions.get(event.key())
        if action and not event.isAutoRepeat():
            action()
            return True
        return False


class MainWindow(QMainWindow):
    """Application window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{short_version()}")
        self.setMinimumSize(980, 620)
        self.config = Config()
        paths.apply_storage_overrides(self.config.get("models_dir", ""), self.config.get("engines_dir", ""))
        self.catalog = VoiceCatalog(self.config)
        self.library = LibraryController(self.config)
        self.reading = ReadingController(self.config, self.catalog)
        self.book: LoadedBook | None = None
        self._voice_test: VoiceTestWorker | None = None
        self._fx_debounce = QTimer(self)
        self._fx_debounce.setSingleShot(True)
        self._fx_debounce.setInterval(150)
        self._fx_debounce.timeout.connect(self._apply_live_voice_fx)
        self._update_checker: UpdateChecker | None = None
        self._update_downloader: UpdateDownloader | None = None

        self._build()
        self.actions = BookActions(self)
        self._connect()
        self._apply_theme()
        self._load_settings()
        self._install_shortcuts()
        QApplication.instance().installEventFilter(_KeyFilter(self))
        self.setAcceptDrops(True)
        self.library.notify()
        if not self._open_last_book():
            self.reading.preload()

    # ── Layout ───────────────────────────────────────────────────────────────
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header())
        middle = QHBoxLayout()
        gap = theme.SPACE["m"]
        middle.setContentsMargins(gap, gap, gap, gap)
        middle.setSpacing(gap)
        self.library_panel = LibraryPanel()
        self.library_panel.setFixedWidth(LibraryPanel.WIDTH)
        self.settings_panel = SettingsPanel()
        self.settings_panel.setFixedWidth(SettingsPanel.WIDTH)

        centre = QWidget()
        centre.setObjectName("ReaderCard")
        centre.setAttribute(Qt.WA_StyledBackground, True)
        column = QVBoxLayout(centre)
        column.setContentsMargins(1, 1, 1, 1)
        column.setSpacing(0)
        toolbar = QWidget()
        toolbar.setObjectName("ReaderToolbar")
        toolbar.setAttribute(Qt.WA_StyledBackground, True)
        top = QHBoxLayout(toolbar)
        top.setContentsMargins(theme.SPACE["m"], theme.SPACE["s"], theme.SPACE["m"], theme.SPACE["s"])
        top.setSpacing(theme.SPACE["s"])
        self.btn_library = IconButton("panel-left", "Afficher ou masquer la bibliothèque (Ctrl+B)")
        self.btn_library.clicked.connect(self.toggle_library)
        top.addWidget(self.btn_library)
        self.btn_voice = IconButton("audio-lines", "Choisir la voix de lecture", text="Voix", flat=False, size=18)
        self.btn_voice.setObjectName("VoicePill")
        self.btn_voice.setPopupMode(QToolButton.InstantPopup)
        self.voice_menu = QMenu(self.btn_voice)
        self.voice_menu.aboutToShow.connect(self._fill_voice_menu)
        self.btn_voice.setMenu(self.voice_menu)
        top.addWidget(self.btn_voice)
        top.addStretch()
        self.btn_summary = IconButton("file-text", "Résumé du livre")
        self.btn_summary.clicked.connect(lambda: self.book and self.actions.summary(self.book.path))
        self.btn_characters = IconButton("users", "Fiche personnages")
        self.btn_characters.clicked.connect(lambda: self.book and self.actions.characters(self.book.path))
        self.btn_notes = IconButton("notebook-pen", "Notes et favoris")
        self.btn_notes.clicked.connect(lambda: self.book and self.actions.notes(self.book.path))
        self.btn_remove_book = IconButton("trash-2", "Retirer le livre ouvert de la bibliothèque")
        self.btn_remove_book.clicked.connect(lambda: self.book and self.actions.remove(self.book.path))
        for button in (self.btn_summary, self.btn_characters, self.btn_notes, self.btn_remove_book):
            top.addWidget(button)
        self.btn_live = IconButton("sparkles", "Lecture vivante IA : voix par personnage et émotions",
                                   text="Lecture vivante", flat=False, size=16, checkable=True)
        self.btn_live.setObjectName("LivePill")
        self.btn_live.clicked.connect(self.reading.toggle_live)
        top.addWidget(self.btn_live)
        column.addWidget(toolbar)
        self.reader = ReaderView()
        column.addWidget(self.reader, 1)
        self.status = QLabel("")
        self.status.setObjectName("Status")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setContentsMargins(theme.SPACE["l"], theme.SPACE["xs"], theme.SPACE["l"], theme.SPACE["s"])
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.recording_row = QWidget()
        rec = QHBoxLayout(self.recording_row)
        rec.setContentsMargins(theme.SPACE["l"], 0, theme.SPACE["l"], theme.SPACE["m"])
        rec.setSpacing(theme.SPACE["s"])
        self.recording_bar = QProgressBar()
        self.recording_bar.setObjectName("Loading")
        self.btn_play_now = QPushButton("Lire maintenant")
        self.btn_play_now.setToolTip("Commencer tout de suite, avec un risque d'arrêts entre les passages")
        self.btn_play_now.clicked.connect(self.reading.play_now)
        rec.addWidget(self.recording_bar, 1)
        rec.addWidget(self.btn_play_now)
        self.recording_row.hide()
        column.addWidget(self.recording_row)

        middle.addWidget(self.library_panel)
        middle.addWidget(centre, 1)
        middle.addWidget(self.settings_panel)
        outer.addLayout(middle, 1)
        self.transport = TransportBar()
        outer.addWidget(self.transport)
        self.setCentralWidget(root)
        for widget in (self.reader.text, self.library_panel.list):
            widget.setAcceptDrops(False)

    def _header(self) -> QWidget:
        """Refined title bar: luminous logo, name, tagline and quick theme switcher."""
        header = QWidget()
        header.setObjectName("Header")
        header.setAttribute(Qt.WA_StyledBackground, True)
        row = QHBoxLayout(header)
        s = theme.SPACE
        row.setContentsMargins(s["l"], s["s"], s["l"], s["s"])
        row.setSpacing(s["m"])
        self._feather = QLabel()
        self._feather.setFixedSize(36, 36)
        self._feather.setAlignment(Qt.AlignCenter)
        row.addWidget(self._feather)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        name = QLabel(APP_NAME)
        name.setObjectName("AppTitle")
        tagline = QLabel("LIRE  ·  ÉCOUTER  ·  EXPORTER")
        tagline.setObjectName("AppSubtitle")
        titles.addWidget(name)
        titles.addWidget(tagline)
        row.addLayout(titles)
        row.addStretch()
        self.btn_help = IconButton("book-open-text", "Aide et tutoriels (F1)",
                                   text="Aide", flat=False, size=18)
        self.btn_help.setObjectName("VoicePill")
        self.btn_help.clicked.connect(self.open_help)
        row.addWidget(self.btn_help)
        self.btn_refresh = IconButton("rotate-ccw", "Rafraîchir tout le logiciel en cas de problème (F5)",
                                      text="Rafraîchir", flat=False, size=18)
        self.btn_refresh.setObjectName("VoicePill")
        self.btn_refresh.clicked.connect(self.refresh_app)
        row.addWidget(self.btn_refresh)
        self.btn_update = IconButton("download", "Vérifier et installer une mise à jour manuellement",
                                     text="Mise à jour", flat=False, size=18)
        self.btn_update.setObjectName("VoicePill")
        self.btn_update.clicked.connect(lambda: self.check_updates(silent=False))
        row.addWidget(self.btn_update)
        self.btn_theme = IconButton("palette", "Choisir un thème visuel et ses couleurs",
                                    text="Thème", flat=False, size=18)
        self.btn_theme.setObjectName("VoicePill")
        self.btn_theme.setPopupMode(QToolButton.InstantPopup)
        self.theme_menu = QMenu(self.btn_theme)
        self.theme_menu.aboutToShow.connect(self._fill_theme_menu)
        self.btn_theme.setMenu(self.theme_menu)
        row.addWidget(self.btn_theme)
        logo = theme.logo_pixmap(36)
        if not logo.isNull():
            self._feather.setPixmap(logo)
        else:
            refresh = lambda: self._feather.setPixmap(theme.manager().icon("feather", "accent", 24).pixmap(24, 24))
            theme.manager().changed.connect(refresh)
            refresh()
        return header

    def _fill_theme_menu(self) -> None:
        menu = self.theme_menu
        menu.clear()
        mgr = theme.manager()
        current = self.config.get("theme", mgr.current.name)
        custom = self.config.get("custom_colors") or {}
        for name in mgr.names:
            bg, accent = mgr.theme_colors(name, custom)
            action = menu.addAction(theme.swatch_icon(bg, accent), name)
            action.setCheckable(True)
            action.setChecked(name == current)
            action.triggered.connect(lambda _=False, n=name: self._select_theme_from_header(n))
        menu.addSeparator()
        color_menu = menu.addMenu("Couleurs personnalisées")
        for key, label in theme.CUSTOMIZABLE.items():
            hex_color = custom.get(key) or mgr.token(key)
            act = color_menu.addAction(theme.swatch_icon(hex_color), f"{label}…")
            act.triggered.connect(lambda _=False, k=key: self._pick_custom_color_from_header(k))
        if custom:
            color_menu.addSeparator()
            reset_act = color_menu.addAction("Réinitialiser les couleurs")
            reset_act.triggered.connect(self._reset_custom_colors)

    def _select_theme_from_header(self, name: str) -> None:
        self._on_theme(name)
        idx = self.settings_panel.combo_theme.findText(name)
        if idx >= 0:
            self.settings_panel.combo_theme.blockSignals(True)
            self.settings_panel.combo_theme.setCurrentIndex(idx)
            self.settings_panel.combo_theme.blockSignals(False)

    def _pick_custom_color_from_header(self, key: str) -> None:
        custom = dict(self.config.get("custom_colors") or {})
        current = QColor(custom.get(key) or theme.manager().token(key))
        color = QColorDialog.getColor(current, self, f"Couleur : {theme.CUSTOMIZABLE[key].lower()}")
        if not color.isValid():
            return
        self._on_custom_color(key, color.name())
        self.settings_panel.set_values(self.config)

    def _reset_custom_colors(self) -> None:
        self.config.set("custom_colors", {})
        self._select_theme_from_header(theme.manager().themes and "Améthyste" or theme.manager().current.name)
        self.settings_panel.set_values(self.config)

    def _connect(self) -> None:
        lib, rd, tp, sp = self.library_panel, self.reading, self.transport, self.settings_panel
        lib.book_selected.connect(self.open_book)
        lib.add_files_requested.connect(self.add_files)
        lib.add_folder_requested.connect(self.add_folder)
        lib.action_requested.connect(self.actions.handle)
        self.library.books_changed.connect(self._on_books_changed)
        self.library.loading.connect(self._on_loading)
        self.library.book_loaded.connect(self._on_book_loaded)
        self.library.load_failed.connect(self._on_load_failed)

        rd.state_changed.connect(self._on_state)
        rd.segment_changed.connect(self._on_segment)
        rd.position_changed.connect(self._on_position)
        rd.status.connect(self._set_status)
        rd.error.connect(self._on_error)
        rd.recording.connect(self._on_recording)
        rd.engine_needed.connect(self.install_engine)
        rd.book_finished.connect(lambda: self.open_neighbour(1))
        rd.live_changed.connect(self._on_live_changed)
        self.reader.position_clicked.connect(rd.play_from_position)

        tp.play_pause.connect(rd.toggle)
        tp.stop.connect(rd.stop)
        tp.emergency.connect(self.emergency_stop)
        tp.restart.connect(rd.restart)
        tp.previous_book.connect(lambda: self.open_neighbour(-1))
        tp.next_book.connect(lambda: self.open_neighbour(1))
        tp.seek.connect(lambda per_mille: rd.seek(int(per_mille / 1000 * len(rd.base))))
        tp.speed_changed.connect(lambda v: self._set_audio("speed", v))
        tp.volume_changed.connect(lambda v: self._set_audio("volume", v))
        tp.export_requested.connect(self.actions.export_audio)
        tp.settings_toggled.connect(self.toggle_settings)

        sp.voice_changed.connect(lambda vid: self._set_voice("selected_voice", vid))
        sp.male_voice_changed.connect(lambda vid: self._set_voice("voice_male_id", vid))
        sp.female_voice_changed.connect(lambda vid: self._set_voice("voice_female_id", vid))
        sp.voice_fx_changed.connect(self._on_voice_fx)
        sp.humanize_changed.connect(self._on_humanize)
        sp.profile_applied.connect(self._on_profile_applied)
        sp.save_profile_requested.connect(self._on_save_profile)
        sp.rename_profile_requested.connect(self._on_rename_profile)
        sp.delete_profile_requested.connect(self._on_delete_profile)
        sp.language_changed.connect(self._on_language)
        sp.test_voice_requested.connect(self.test_voice)
        sp.cancel_test_requested.connect(self.cancel_voice_test)
        sp.manage_voices_requested.connect(self.manage_voices)
        sp.voice_studio_requested.connect(self.open_voice_studio)
        sp.characters_requested.connect(self._open_characters)
        sp.harmonize_toggled.connect(self._on_harmonize)
        sp.emotion_toggled.connect(lambda on: self._set_reading_option("emotion_mode", on))
        sp.cinematic_toggled.connect(lambda on: self._set_reading_option("cinematic_mode", on))
        sp.live_reading_requested.connect(rd.toggle_live)
        sp.theme_changed.connect(self._on_theme)
        sp.custom_color_changed.connect(self._on_custom_color)
        sp.font_size_changed.connect(self._on_font_size)
        sp.dyslexia_toggled.connect(self._on_dyslexia)
        sp.reset_requested.connect(self.reset_settings)
        sp.update_requested.connect(lambda: self.check_updates(silent=False))
        sp.output_changed.connect(self._on_output)
        sp.models_dir_changed.connect(lambda path: self._set_storage_dir("models_dir", path))
        sp.engines_dir_changed.connect(lambda path: self._set_storage_dir("engines_dir", path))
        theme.manager().changed.connect(self._apply_stylesheet)

    def _install_shortcuts(self) -> None:
        bindings = {
            "Escape": self.reading.stop, "Ctrl+R": self.reading.restart,
            QKeySequence.ZoomIn: lambda: self.change_font(+1), "Ctrl+=": lambda: self.change_font(+1),
            QKeySequence.ZoomOut: lambda: self.change_font(-1),
            "Ctrl+F": self._focus_search, "Ctrl+,": self.toggle_settings, "Ctrl+B": self.toggle_library,
            "Ctrl+O": self.add_files, "F1": self.open_help, "F5": self.refresh_app,
        }
        for key, slot in bindings.items():
            QShortcut(QKeySequence(key), self, activated=slot)

    # ── Settings ─────────────────────────────────────────────────────────────
    def _on_output(self, name: str) -> None:
        self.config.set("audio_device", name)
        set_output_device(name)
        self._set_status(f"Le son est envoyé vers : {current_output_name()}")
        self.reading.settings_changed()

    def _set_storage_dir(self, key: str, folder: str) -> None:
        self.config.set(key, folder)
        paths.apply_storage_overrides(self.config.get("models_dir", ""), self.config.get("engines_dir", ""))
        self._refresh_voices()
        self._set_status(f"Dossier mis à jour : {folder or 'dossier du logiciel'}")

    def _load_settings(self) -> None:
        cfg = self.config
        set_output_device(cfg.get("audio_device", ""))
        self.settings_panel.set_values(cfg)
        self._refresh_voices()
        self.transport.set_audio_values(int(cfg.get("speed", 100)), int(cfg.get("volume", 95)))
        self.reader.set_font(int(cfg.get("font_size", theme.BOOK_SIZE)), bool(cfg.get("dyslexia_mode")))
        self.settings_panel.setVisible(bool(cfg.get("settings_visible", False)))
        self.transport.btn_settings.setChecked(self.settings_panel.isVisible())
        geometry = cfg.get("window_geometry", "")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        else:
            self.resize(1280, 800)

    def _refresh_voices(self) -> None:
        self.catalog.refresh()
        lang = self.config.get("ui_language", "fr")
        selected = self.catalog.default_voice(lang)
        self.settings_panel.set_voices(self.catalog.ordered(lang), selected["id"] if selected else "",
                                       self.config.get("voice_male_id", ""),
                                       self.config.get("voice_female_id", ""))
        self.btn_voice.setText(f"  Voix : {selected['name'].split(' — ')[0]}" if selected else "  Voix")

    def _fill_voice_menu(self) -> None:
        """Voices of the current language and personal voices, then voice tools."""
        menu = self.voice_menu
        menu.clear()
        lang = self.config.get("ui_language", "fr")
        current = self.catalog.default_voice(lang)
        engine_label = None
        for voice in self.catalog.ordered(lang):
            if voice.get("language", "fr") != lang and not voice.get("is_custom"):
                continue
            engine = get_engine(voice["engine"])
            if engine and engine.label != engine_label:
                engine_label = engine.label
                menu.addSection(engine_label)
            slow = " (lente)" if voice.get("slow") else ""
            slow += " (à installer)" if voice.get("to_install") else ""
            action = menu.addAction(voice["name"] + slow)
            action.setCheckable(True)
            action.setChecked(bool(current) and voice["id"] == current["id"])
            action.triggered.connect(lambda _=False, vid=voice["id"]: self._choose_voice(vid))
        menu.addSeparator()
        menu.addAction("Tester la voix", self.test_voice)
        menu.addAction("Gérer, importer ou partager des voix…", self.manage_voices)

    def _choose_voice(self, voice_id: str) -> None:
        self._set_voice("selected_voice", voice_id)
        self._refresh_voices()

    def _set_voice(self, key: str, voice_id: str) -> None:
        self.config.set(key, voice_id)
        if key == "selected_voice":
            voice = self.catalog.get(voice_id)
            if voice:
                self.config.set("tts_engine", voice["engine"])
                self.btn_voice.setText(f"  Voix : {voice['name'].split(' — ')[0]}")
                WorkerClient.close_unused(keep_engine=voice["engine"])
        if key == "selected_voice" and self.book:
            # A narrator chosen in the character sheet would keep hiding the voice just chosen.
            self.config.book_meta(self.book.path)["narrator_voice"] = ""
            self.config.save()
        testing = self._voice_test is not None and self._voice_test.isRunning()
        self.cancel_voice_test()
        self.reading.settings_changed(immediate=(key == "selected_voice"), new_voice=True)
        if testing and key == "selected_voice":
            self.test_voice()                   # keep testing, with the voice just chosen
        if key == "selected_voice" and self.reading.state == "idle" and not self.reading.base:
            self.reading.preload()

    def _set_audio(self, key: str, value: int) -> None:
        self.config.set(key, value)
        self.reading.settings_changed(immediate=(key == "speed"))

    def _set_reading_option(self, key: str, value: bool) -> None:
        self.config.set(key, value)
        self.reading.settings_changed()

    def _on_language(self, code: str) -> None:
        self.config.set("ui_language", code)
        self._refresh_voices()

    def _apply_theme(self) -> None:
        theme.register_fonts()
        QApplication.instance().setFont(theme.ui_font())
        theme.manager().apply(self.config.get("theme"), self.config.get("custom_colors"))

    def _apply_stylesheet(self) -> None:
        QApplication.instance().setStyleSheet(theme.manager().stylesheet())

    def _on_theme(self, name: str) -> None:
        self.config.set("theme", name)
        theme.manager().apply(name, self.config.get("custom_colors"))

    def _on_custom_color(self, key: str, color: str) -> None:
        colors = dict(self.config.get("custom_colors") or {})
        colors[key] = color
        self.config.set("custom_colors", colors, save=False)
        self._on_theme(theme.CUSTOM_THEME)

    def _on_font_size(self, size: int) -> None:
        self.config.set("font_size", size)
        self.reader.set_font(size, bool(self.config.get("dyslexia_mode")))

    def _on_dyslexia(self, enabled: bool) -> None:
        self.config.set("dyslexia_mode", enabled)
        self.reader.set_font(int(self.config.get("font_size")), enabled)

    def change_font(self, delta: int) -> None:
        """Ctrl+ / Ctrl−."""
        size = max(12, min(40, int(self.config.get("font_size", theme.BOOK_SIZE)) + delta))
        self.settings_panel.spin_font.setValue(size)

    def reset_settings(self) -> None:
        """« Paramètres d'origine »: speed ×1, volume 95 %, text 18 px, no dyslexia mode."""
        self.transport.set_speed(100, emit=True)
        self.transport.volume.setValue(95)
        self.settings_panel.spin_font.setValue(theme.BOOK_SIZE)
        self.settings_panel.chk_dyslexia.setChecked(False)
        self._set_status("Paramètres d'origine rétablis.")

    def open_help(self) -> None:
        """Open the help and tutorials."""
        HelpDialog(self, on_tour=self.start_tour).exec()

    def start_tour(self) -> None:
        """Show each area of the window, one after the other."""
        sp, tp = self.settings_panel, self.transport
        for panel, width in ((self.library_panel, LibraryPanel.WIDTH), (sp, SettingsPanel.WIDTH)):
            panel.setFixedWidth(width)
            panel.show()
        tp.btn_settings.setChecked(True)
        sp.tabs.setCurrentIndex(0)
        QApplication.processEvents()          # the areas need their final place
        self._tour = GuidedTour(self, [
            (self.library_panel, "1. Votre bibliothèque", "Ajoutez vos livres ici, puis cliquez sur un livre pour l'ouvrir."),
            (self.reader, "2. Le texte", "Le passage lu est surligné. Cliquez sur une phrase pour lire à partir de là."),
            (tp.btn_play, "3. Lire et mettre en pause", "Ce bouton ou la touche Espace lance la lecture."),
            (tp.btn_emergency, "4. Arrêt d'urgence", "Coupe immédiatement toutes les voix. La touche F12 fait la même chose partout dans le logiciel."),
            (self.btn_characters, "5. Fiche personnages", "Donnez une voix et un volume à chaque personnage du livre."),
            (self.btn_live, "6. Lecture vivante", "Chaque personnage parle avec sa voix et son émotion."),
            (sp, "7. Les réglages", "Voix : qui lit et comment. Lecture : sortie du son et interprétation. Affichage : thème et texte. Système : dossiers et mises à jour."),
            (tp.btn_export, "8. Exporter", "Transformez le livre en fichier audio WAV ou MP3."),
            (self.btn_help, "9. Besoin d'aide ?", "Tous les tutoriels sont ici, ou avec la touche F1."),
        ])

    def emergency_stop(self) -> None:
        """Silence every voice, whichever window started it."""
        stop_everything()
        self._set_status("Arrêt d'urgence : toutes les voix sont coupées.")

    def _open_characters(self) -> None:
        if self.book:
            self.actions.characters(self.book.path)
        else:
            self._set_status("Ouvrez d'abord un livre pour voir ses personnages.")

    def refresh_app(self) -> None:
        """Stop active playback/tasks and reload UI, voices, library and current book."""
        self.cancel_voice_test()
        self.reading.stop()
        theme.manager()._icon_cache.clear()
        self._apply_theme()
        self._apply_stylesheet()
        self._refresh_voices()
        self.library.notify()
        if self.book and book_status(self.book.path) == "ok":
            self._save_position()
            self.library.open(self.book.path)
        else:
            self.reading.preload()
        self._set_status("Logiciel rafraîchi.")

    # ── Updates ──────────────────────────────────────────────────────────────
    def check_updates(self, silent: bool = False) -> None:
        """Check GitHub Releases for a newer installer."""
        if not GITHUB_REPO:
            if not silent:
                QMessageBox.information(
                    self, "Mises à jour",
                    f"Version actuelle : {APP_VERSION}.\n\n"
                    "Pour activer les mises à jour automatiques, renseignez GITHUB_REPO "
                    "dans laplume/__init__.py (ex. \"MonNom/LaPlumeLumineuse3\").")
            return
        if self._update_checker and self._update_checker.isRunning():
            if not silent:
                self._set_status("Vérification des mises à jour déjà en cours…")
            return
        if not silent:
            self._set_status("Vérification des mises à jour…")
            self.btn_update.setEnabled(False)
        checker = UpdateChecker(GITHUB_REPO)
        checker.update_available.connect(self._on_update_available)
        checker.finished.connect(lambda: self.btn_update.setEnabled(True))
        if not silent:
            checker.up_to_date.connect(lambda: (
                self._set_status(f"À jour (v{APP_VERSION})."),
                QMessageBox.information(
                    self, "Mises à jour", f"Vous utilisez déjà la dernière version ({APP_VERSION})."),
            ))
            checker.failed.connect(lambda msg: (
                self._set_status("Vérification des mises à jour impossible."),
                QMessageBox.warning(self, "Mises à jour", f"Vérification impossible :\n{msg}"),
            ))
        self._update_checker = checker
        checker.start()

    def _on_update_available(self, info: ReleaseInfo) -> None:
        notes = f"\n\n{info.notes[:400]}" if info.notes else ""
        answer = QMessageBox.question(
            self, "Mise à jour disponible",
            f"Une nouvelle version ({info.version}) est disponible (version actuelle : {APP_VERSION})."
            f"{notes}\n\nTélécharger et installer maintenant ?")
        if answer != QMessageBox.Yes:
            return
        progress = QProgressDialog("Téléchargement de la mise à jour…", "Annuler", 0, 100, self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setAutoClose(True)
        dl = UpdateDownloader(info)
        dl.progress.connect(progress.setValue)
        dl.downloaded.connect(lambda path: self._install_update(progress, path))
        dl.failed.connect(lambda msg: (progress.close(), QMessageBox.warning(self, "Mise à jour", msg)))
        progress.canceled.connect(dl.cancel)
        self._update_downloader = dl
        dl.start()
        progress.exec()

    def _install_update(self, progress: QProgressDialog, installer_path: str) -> None:
        progress.close()
        if sys.platform == "win32":
            subprocess.Popen([installer_path])
            self.close()
            return
        folder = str(Path(installer_path).parent)
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, folder])
        QMessageBox.information(
            self, "Mise à jour téléchargée",
            f"L'archive de mise à jour a été téléchargée ici :\n{installer_path}\n\n"
            "Extrayez-la pour remplacer l'ancienne version.",
        )

    # ── Panels ───────────────────────────────────────────────────────────────
    def _animate_panel(self, panel: QWidget, width: int, show: bool) -> None:
        panel.setMinimumWidth(0)
        anim = QPropertyAnimation(panel, b"maximumWidth", self)
        anim.setDuration(theme.ANIMATION_MS)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        if show:
            panel.setMaximumWidth(0)
            panel.show()
            anim.setStartValue(0)
            anim.setEndValue(width)
            anim.finished.connect(lambda: panel.setFixedWidth(width))
        else:
            anim.setStartValue(panel.width())
            anim.setEndValue(0)
            anim.finished.connect(panel.hide)
        anim.start(QPropertyAnimation.DeleteWhenStopped)

    def toggle_settings(self) -> None:
        """Ctrl+, : show or hide the settings panel."""
        show = not self.settings_panel.isVisible()
        self._animate_panel(self.settings_panel, SettingsPanel.WIDTH, show)
        self.transport.btn_settings.setChecked(show)
        self.config.set("settings_visible", show)

    def toggle_library(self) -> None:
        """Ctrl+B : show or hide the library."""
        self._animate_panel(self.library_panel, LibraryPanel.WIDTH, not self.library_panel.isVisible())

    def _focus_search(self) -> None:
        if not self.library_panel.isVisible():
            self.toggle_library()
        self.library_panel.focus_search()

    # ── Library ──────────────────────────────────────────────────────────────
    def add_files(self) -> None:
        """« Ajouter des fichiers »."""
        files, _ = QFileDialog.getOpenFileNames(self, "Ajouter des livres", "", FILE_DIALOG_FILTER)
        self._add(files)

    def add_folder(self) -> None:
        """« Ajouter un dossier »."""
        folder = QFileDialog.getExistingDirectory(self, "Ajouter un dossier de livres")
        if folder:
            self._add([folder])

    def _add(self, paths: list[str]) -> None:
        first = self.library.add_paths(paths) if paths else ""
        if first and (not self.book or self.reading.state not in (PLAYING, PAUSED)):
            self.open_book(first)

    def open_book(self, path: str) -> None:
        """Open a book from the library."""
        path = self.library.library.find(path) or path
        status = book_status(path)
        if status != "ok":
            self._set_status("Ce livre est sur un lecteur débranché. Branchez-le puis réessayez."
                             if status == "unavailable" else "Fichier introuvable : il a été déplacé ou supprimé.")
            return
        self._save_position()
        self.reading.stop()
        self.library.open(path)

    def open_neighbour(self, delta: int) -> None:
        """Previous / next book."""
        current = self.book.path if self.book else (self.library.library.current or "")
        target = self.library.neighbour(current, delta)
        if target:
            self.open_book(target)

    def _open_last_book(self) -> bool:
        current = self.library.library.current
        if current and book_status(current) == "ok":
            self.open_book(current)
            return True
        return False

    def _on_books_changed(self, infos: list) -> None:
        self.library_panel.set_books(infos)
        if self.book:
            self.library_panel.set_current(self.book.path)

    def _on_loading(self, path: str) -> None:
        self.library_panel.set_current(path)
        self.reader.show_message("Chargement du livre…")
        self._set_status("")

    def _on_book_loaded(self, book: LoadedBook) -> None:
        self.book = book
        meta = self.config.book_meta(book.path)
        self.reader.set_book(book.text, meta.get("title") or pretty_title(Path(book.path).stem),
                             book.segments[0].start if book.segments else -1)
        position = self.library.library.position(book.path)
        self.reading.set_book(book, position.chunk if position.total else 0)
        self.transport.set_progress(position.chunk, max(1, len(book.segments)))
        words = f"{book.word_count:,}".replace(",", " ")
        resume = f" · reprise à {position.percent} %" if position.chunk else ""
        self._set_status(f"{book.format_label} · {words} mots{resume}. Appuyez sur Espace pour lire.")

    def _on_load_failed(self, path: str, message: str) -> None:
        self.book = None
        self.reading.set_book(None)
        self.reader.show_message(f"Impossible d'ouvrir ce livre.\n\n{message}")

    # ── Reading feedback ─────────────────────────────────────────────────────
    def _on_recording(self, ready: int, total: int, eta: int) -> None:
        """Progress of the neural voices recorded ahead of the reading."""
        self.recording_row.setVisible(ready < total)
        self.btn_play_now.setVisible(eta >= 0)
        self.recording_bar.setRange(0, max(1, total))
        self.recording_bar.setValue(ready)
        text = f"Enregistrement des voix : {ready} / {total} passages"
        if eta == 0:
            text += " — préparation…"
        elif eta >= 60:
            text += f" — lecture dans environ {round(eta / 60)} min"
        elif eta > 0:
            text += f" — lecture dans environ {eta} s"
        self.recording_bar.setFormat(text)

    def _on_state(self, state: str) -> None:
        if state not in (PLAYING, PAUSED):
            self.recording_row.hide()
        self.transport.set_playing(state in (PLAYING, PREPARING))
        if state == PREPARING:
            self._set_status("Préparation de la lecture vivante IA…")

    def _on_segment(self, start: int, end: int, index: int) -> None:
        self.reader.highlight(start, end, scroll=self.reading.state != "idle" or index > 0)
        if self.book:
            self.reader.set_chapter(self.book.analysis.chapter_at(start))

    def _on_position(self, index: int, total: int) -> None:
        self.transport.set_progress(index, total)
        if self.book:
            self.library.library.set_position(self.book.path, min(index, total - 1), total)

    def _on_live_changed(self, active: bool) -> None:
        self.btn_live.setChecked(active)
        self.settings_panel.set_live_active(active)
        self._set_status("Lecture vivante IA activée." if active else "Lecture simple.")

    def _on_error(self, message: str) -> None:
        self._set_status(message)
        QMessageBox.warning(self, "Lecture impossible", message)

    def _set_status(self, message: str) -> None:
        self.status.setText(message)

    def _save_position(self) -> None:
        if self.book and self.reading.base:
            index = self.reading.index
            self.library.library.set_position(self.book.path, index, len(self.reading.base))
            chapter = self.book.analysis.chapter_at(self.reading.base[min(index, len(self.reading.base) - 1)].start)
            self.config.book_meta(self.book.path)["last_chapter"] = chapter
            self.config.save()

    # ── Voices ───────────────────────────────────────────────────────────────
    def _apply_live_voice_fx(self) -> None:
        if self._voice_test and self._voice_test.isRunning():
            self._voice_test.notify_fx_changed()
        self.reading.settings_changed()

    def _on_voice_fx(self, fx: dict) -> None:
        self.config.set("voice_fx", fx)
        self._fx_debounce.start()

    def _on_humanize(self, level: str) -> None:
        self.config.set("humanize", level)
        self._fx_debounce.start()

    def _on_harmonize(self, on: bool) -> None:
        self.config.set("harmonize", on)
        if self._voice_test:
            self._voice_test.harmonize = on
        self._fx_debounce.start()

    def _on_profile_applied(self, profile: dict) -> None:
        base_vid = profile.get("base_voice_id", "")
        if base_vid and self.catalog.get(base_vid):
            self._set_voice("selected_voice", base_vid)
            self._refresh_voices()
        if profile.get("voice_fx"):
            self.config.set("voice_fx", dict(profile["voice_fx"]))
        if profile.get("humanize"):
            self.config.set("humanize", profile["humanize"])
        self.settings_panel.set_values(self.config)
        self.settings_panel.voice_fx_editor.set_profiles(self.config.voice_profiles(), profile.get("id", ""))
        self.reading.settings_changed(immediate=True)
        self._set_status(f"Profil de voix appliqué : {profile.get('name', '')}")

    def _on_save_profile(self, name: str) -> None:
        import re
        slug = re.sub(r"[^\w\-]+", "_", name.lower()).strip("_") or "profil"
        pid = f"PROFILE::{slug}"
        voice = self.catalog.get(self.config.get("selected_voice")) or self.catalog.default_voice()
        profile = {
            "id": pid,
            "name": name,
            "base_voice_id": voice["id"] if voice else "",
            "voice_fx": dict(self.settings_panel.voice_fx_editor.value()),
            "humanize": self.config.get("humanize", "naturel"),
        }
        self.config.save_voice_profile(profile)
        self.settings_panel.voice_fx_editor.set_profiles(self.config.voice_profiles(), pid)
        self._set_status(f"Profil de voix enregistré : {name}")

    def _on_rename_profile(self, profile_id: str, new_name: str) -> None:
        if self.config.rename_voice_profile(profile_id, new_name):
            self.settings_panel.voice_fx_editor.set_profiles(self.config.voice_profiles(), profile_id)
            self._set_status(f"Profil renommé : {new_name}")

    def _on_delete_profile(self, profile_id: str) -> None:
        if self.config.delete_voice_profile(profile_id):
            self.settings_panel.voice_fx_editor.set_profiles(self.config.voice_profiles())
            self._set_status("Profil de voix supprimé.")

    def test_voice(self) -> None:
        """« Tester la voix » (can be cancelled)."""
        voice = self.catalog.get(self.config.get("selected_voice")) or self.catalog.default_voice()
        if not voice:
            self.settings_panel.set_testing(False, "Aucune voix disponible.")
            return
        self.cancel_voice_test()
        stop_everything()                       # never two voices together
        worker = VoiceTestWorker(voice, int(self.config.get("speed", 100)) / 100,
                                 int(self.config.get("volume", 95)) / 100,
                                 voice_fx=self.config.get("voice_fx"),
                                 humanize=self.config.get("humanize", "off"),
                                 loop=True, harmonize=bool(self.config.get("harmonize", True)),
                                 fx_provider=lambda: (self.config.get("voice_fx"), self.config.get("humanize", "off")))
        worker.status.connect(lambda msg: self.settings_panel.set_testing(True, msg))
        worker.done.connect(lambda msg: self.settings_panel.set_testing(False, msg))
        worker.failed.connect(lambda msg: self.settings_panel.set_testing(False, msg))
        for signal in (worker.status, worker.done, worker.failed):
            signal.connect(self._set_status)
        self._voice_test = worker
        self.settings_panel.set_testing(True, "Test de la voix…")
        worker.start()

    def cancel_voice_test(self) -> None:
        """Stop the running voice test."""
        retire(self._voice_test)
        self._voice_test = None
        self.settings_panel.set_testing(False, "")

    def manage_voices(self) -> None:
        """« Gérer les voix… »."""
        dialog = VoiceManagerDialog(self, self.config)
        dialog.voices_changed.connect(self._refresh_voices)
        dialog.exec()
        self._refresh_voices()

    def open_voice_studio(self) -> None:
        """« Studio Vocal… » : full voice creation and modification studio."""
        dialog = VoiceStudioDialog(
            self, self.config, self.catalog,
            language=self.config.get("ui_language", "fr"),
            initial_voice_id=self.config.get("selected_voice", ""),
        )
        dialog.voices_changed.connect(self._refresh_voices)
        dialog.exec()
        self._refresh_voices()
        self.settings_panel.voice_fx_editor.set_profiles(self.config.voice_profiles())

    def install_engine(self, engine_name: str) -> None:
        """The chosen voice needs an engine that is not installed yet."""
        engine = get_engine(engine_name)
        if not engine:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Installer une voix")
        box.setText(f"Cette voix utilise le moteur « {engine.label} », qui n'est pas encore installé "
                    f"({getattr(engine, 'install_size', '')}).\n\nL'installer maintenant ? "
                    "En attendant, vous pouvez lire avec Siwis (hors ligne).")
        install = box.addButton("Installer", QMessageBox.AcceptRole)
        online = box.addButton("Lire avec Siwis", QMessageBox.ActionRole)
        box.addButton("Annuler", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is install:
            dialog = EngineInstallDialog(self, engine)
            dialog.exec()
            self._refresh_voices()
            if dialog.success:
                self.reading.play()
        elif box.clickedButton() is online:
            self._choose_voice("PIPER::fr_FR-siwis-medium")
            self.reading.play()

    # ── Drag & drop, closing ─────────────────────────────────────────────────
    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        self._add([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])

    def closeEvent(self, event) -> None:  # noqa: N802
        self._save_position()
        self.cancel_voice_test()
        self.reading.shutdown()
        self.library.wait_all()
        self.config.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode())
        event.accept()
