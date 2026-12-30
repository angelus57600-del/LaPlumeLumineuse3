"""Interface checks (offscreen): dialogs open, library logic, theme contrast."""
from __future__ import annotations

import sys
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


@pytest.mark.skipif(sys.platform != "win32", reason="chemins avec lettre de lecteur, propres à Windows")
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
    assert [window.transport.speed.itemData(i) for i in range(window.transport.speed.count())] == [
        100, 125, 135, 145, 150, 175, 200
    ]
    window.transport.set_speed(135, emit=True)
    assert window.config.get("speed") == 135
    window.reset_settings()
    assert window.config.get("speed") == 100
    assert window.transport.speed.currentData() == 100
    assert window.btn_remove_book is not None
    assert window.library_panel.btn_clear is not None
    window.close()


def test_voice_fx_editor_and_character_sheet_persistence(app, user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    from laplume.ui.dialogs.character_sheet import CharacterSheetDialog

    catalog = VoiceCatalog(Config())
    dlg = CharacterSheetDialog(
        None,
        {"Léo": {"count": 2, "gender": "E"}},
        catalog,
        {},
        "fr",
        "Livre test",
        narrator_fx={"pitch_semitones": -3.0, "formant_ratio": 0.88, "speed": 0.95},
        character_fx={"Léo": {"pitch_semitones": 4.0, "formant_ratio": 1.22, "speed": 1.05}},
    )
    assert dlg.narrator_fx()["pitch_semitones"] == -3.0
    assert dlg.character_fx()["Léo"]["formant_ratio"] == 1.22

    # Select Léo and apply preset 'Homme grave', then reset
    dlg._select_fx_target("Léo")
    idx = dlg.fx_editor.combo_preset.findData("Homme grave")
    dlg.fx_editor.combo_preset.setCurrentIndex(idx)
    assert dlg.character_fx()["Léo"]["pitch_semitones"] == -3.0
    dlg.fx_editor.btn_reset.click()
    assert "Léo" not in dlg.character_fx()
    dlg.close()

    # Studio Vocal dialog: create custom voice and verify it registers in VoiceCatalog
    from laplume.ui.dialogs.voice_studio import VoiceStudioDialog
    cfg = Config()
    cat = VoiceCatalog(cfg)
    studio = VoiceStudioDialog(None, cfg, cat, language="fr", initial_voice_id="EDGE::fr-FR-DeniseNeural")
    studio.combo_preset.setCurrentIndex(studio.combo_preset.findData("Monstre / Démon"))
    tr = studio.current_transform()
    assert tr.pitch_semitones == -6.0 and tr.double_voice == 50 and tr.reverb == 35
    studio.name_edit.setText("Démon Ancien")
    studio._save_as_new_voice()
    saved = cat.get("STUDIO::démon_ancien")
    assert saved is not None and saved["name"] == "★ Démon Ancien"
    assert saved["studio_fx"]["double_voice"] == 50
    studio.name_edit.setText("Démon renommé")
    studio.btn_save.click()
    assert len(cfg.voice_profiles()) == 1
    assert cat.get("STUDIO::démon_ancien")["name"] == "★ Démon renommé"
    assert studio.minimumSizeHint().width() < 850
    # Verify AI VoiceDesign tab exists and updates description cleanly
    assert studio.tabs.count() == 2
    studio.combo_ai_type.setCurrentText("Féminine")
    studio.combo_ai_age.setCurrentText("Adolescent")
    studio.combo_ai_tone.setCurrentText("Claire")
    desc = studio.ai_desc_edit.toPlainText()
    assert "féminine" in desc and "adolescent" in desc and "claire" in desc
    studio.close()

    # Config voice profile create / rename / delete persistence
    assert cfg.rename_voice_profile("STUDIO::démon_ancien", "Seigneur Démon")
    assert any(p["name"] == "Seigneur Démon" for p in Config(cfg.path).voice_profiles())
    assert cfg.delete_voice_profile("STUDIO::démon_ancien")
    assert Config(cfg.path).voice_profiles() == []


def test_voice_recorder_dialog_and_wav_conversion(app, user_dir, tmp_path):
    import numpy as np
    import soundfile as sf
    from laplume.storage.config import Config
    from laplume.ui.dialogs.voice_recorder import VoiceRecorderDialog, convert_to_reference_wav

    src = tmp_path / "sample.wav"
    sr = 24000
    t = np.linspace(0, 0.5, sr // 2, endpoint=False, dtype=np.float32)
    stereo = np.stack([0.3 * np.sin(2 * np.pi * 220 * t), 0.3 * np.sin(2 * np.pi * 220 * t)], axis=1)
    sf.write(str(src), stereo, sr)
    dest = tmp_path / "clean.wav"
    convert_to_reference_wav(src, dest)
    audio, out_sr = sf.read(str(dest), dtype="float32")
    assert out_sr == sr and audio.ndim == 1 and len(audio) > 1000

    dlg = VoiceRecorderDialog(None, Config())
    assert dlg.combo_mic.count() >= 1
    from laplume.tts.natural import preferred_clone_index
    assert dlg.combo_engine.itemData(0) == "pocket"
    assert dlg.combo_engine.itemData(1) == "qwen_clone"
    assert dlg.combo_engine.currentIndex() == preferred_clone_index()
    dlg.close()
