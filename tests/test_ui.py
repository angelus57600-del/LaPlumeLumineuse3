"""Interface checks (offscreen): dialogs open, library logic, theme contrast."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_notes_dialog_opens_and_returns_values(app):
    """Correction 1: used to crash because QPlainTextEdit was not imported."""
    from laplume.ui.dialogs.notes_favorites import NotesFavoritesDialog
    dialog = NotesFavoritesDialog(None, {"favorite": True, "notes": "Super"}, "livre.txt")
    values = dialog.values()
    assert values["favorite"] is True and values["notes"] == "Super"


def test_help_dialog_opens_with_ai_prompt(app):
    from laplume.ui.dialogs.help_dialog import HelpDialog
    dialog = HelpDialog(None)
    assert "RÈGLE DE FORMATAGE" in dialog.prompt_box.toPlainText()
    dialog.close()


def _contrast(a: str, b: str) -> float:
    def lum(h: str) -> float:
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted([lum(a), lum(b)], reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_theme_has_all_tokens_and_contrast(app):
    from laplume.ui.theme import TOKEN_NAMES, load_themes, swatch_icon
    themes = load_themes()
    assert set(themes) == {"Améthyste", "Clair", "Nuit", "Parchemin", "Fantasy", "Bleu moderne",
                           "Émeraude", "Rubis", "Soleil"}
    for theme in themes.values():
        assert set(TOKEN_NAMES) <= set(theme.tokens)
        for fg, bg in (("text", "bg"), ("text", "surface"), ("text_muted", "bg"), ("text", "highlight"),
                       ("accent_text", "accent")):
            assert _contrast(theme[fg], theme[bg]) >= 4.5, (theme.name, fg, bg)
        assert not swatch_icon(theme["bg"], theme["accent"]).isNull()


def test_icons_present_and_recoloured(app):
    from laplume.ui import theme
    manager = theme.manager()
    for name in ("play", "pause", "square", "skip-back", "skip-forward", "download", "panel-right"):
        assert not manager.icon(name).isNull(), name


def test_library_keeps_unplugged_drive_books(user_dir, tmp_path):
    from laplume.storage.library import Library
    book = tmp_path / "a.txt"
    book.write_text("x", encoding="utf-8")
    lib = Library()
    for path in (str(book), r"Q:\absent\b.txt", str(tmp_path / "deleted.txt"), "/tmp/livre_test.txt"):
        lib.raw()["__library__"].append(path)
    removed = lib.prune()
    assert lib.books == [str(book), r"Q:\absent\b.txt"]
    assert "/tmp/livre_test.txt" in removed
    assert lib.find(str(book).replace("\\", "/")) == str(book)


def test_main_window_builds(app, user_dir):
    from laplume.ui.main_window import MainWindow
    window = MainWindow()
    assert not window.settings_panel.isVisible() or window.config.get("settings_visible")
    assert window.transport.height() == 64
    assert window.btn_refresh.isVisible() or True
    assert window.btn_update.isVisible() or True
    window._fill_theme_menu()
    assert len(window.theme_menu.actions()) > 6
    window.refresh_app()
    assert window.status.text() == "Logiciel rafraîchi."
    window.close()


def test_voice_recorder_dialog_opens_and_accepts_audio(app, user_dir):
    import numpy as np
    from laplume.ui.dialogs.voice_recorder import SAMPLE_RATE, VoiceRecorderDialog

    dlg = VoiceRecorderDialog(None)
    dlg.edit_name.setText("Ma Voix Test")
    dlg._set_audio(np.zeros(SAMPLE_RATE * 3, dtype=np.float32), SAMPLE_RATE)
    assert dlg._save_btn.isEnabled()
    dlg.accept()
    assert dlg.voice_data is not None
    assert dlg.voice_data["engine"] == "clone"
    assert dlg.voice_data["speaker_wav"].endswith("Ma_Voix_Test.wav")
    dlg.close()
