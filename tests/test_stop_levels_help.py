"""Emergency stop, harmonized volumes, help pages and settings tabs."""
from __future__ import annotations

import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from laplume.tts import emergency  # noqa: E402
from laplume.tts.voice_fx import postprocess_audio, speech_loudness  # noqa: E402

SR = 24000


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _speech(level: float, seconds: float = 3.0) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    tone = sum(np.sin(2 * np.pi * 160 * k * t) / k for k in range(1, 12))
    return (level * tone * (0.55 + 0.45 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def test_loudness_matches_the_standard():
    """BS.1770: a full-scale 997 Hz sine reads -3.01 LUFS."""
    t = np.arange(48000 * 3) / 48000
    assert speech_loudness(np.sin(2 * np.pi * 997 * t), 48000) == pytest.approx(-3.01, abs=0.1)


def test_faint_and_loud_voices_end_at_the_same_level():
    levels = [speech_loudness(postprocess_audio(_speech(g), SR, harmonize=True)[0], SR) for g in (0.02, 0.1, 0.5)]
    assert max(levels) - min(levels) < 1.0
    raw = [speech_loudness(_speech(g), SR) for g in (0.02, 0.5)]
    assert raw[1] - raw[0] > 20


def test_pauses_do_not_count_and_silence_is_left_alone():
    voice = _speech(0.1)
    padded = np.concatenate([voice, np.zeros(SR * 5, np.float32)])
    assert speech_loudness(padded, SR) == pytest.approx(speech_loudness(voice, SR), abs=0.7)
    silent, _ = postprocess_audio(np.zeros(SR, np.float32), SR, harmonize=True)
    assert not silent.any()


def test_character_volume_still_applies_after_harmonization():
    low, _ = postprocess_audio(_speech(0.1), SR, {"volume_pct": 50}, harmonize=True)
    full, _ = postprocess_audio(_speech(0.1), SR, harmonize=True)
    assert speech_loudness(full, SR) - speech_loudness(low, SR) == pytest.approx(6.0, abs=0.5)


def test_emergency_stop_reaches_every_source_even_if_one_fails():
    class Source:
        def __init__(self, fails=False):
            self.fails, self.stopped = fails, False

        def stop(self):
            self.stopped = True
            if self.fails:
                raise ValueError("x")

    sources = [Source(True), Source(), Source(True)]
    for source in sources:
        emergency.register(source)
    emergency.stop_everything()
    assert all(s.stopped for s in sources)


def test_f12_stops_reading_test_and_previews_under_a_dialog(app, user_dir, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from laplume.tts import voice_test
    from laplume.tts.base import get_engine
    from laplume.tts.player import AudioPlayer
    from laplume.ui.dialogs.voice_manager import VoiceManagerDialog
    from laplume.ui.main_window import MainWindow

    blocks: list[float] = []
    monkeypatch.setattr(AudioPlayer, "write_block", lambda self, a, sr: (blocks.append(1), time.sleep(0.01)))
    engine = get_engine("piper")
    monkeypatch.setattr(engine, "available", lambda: True)
    monkeypatch.setattr(engine, "synthesize", lambda voice, request: (_speech(0.1), SR))
    window = MainWindow()
    window.show()
    worker = voice_test.VoiceTestWorker({"id": "x", "name": "x", "engine": "piper"}, loop=True)
    worker.start()
    limit = time.time() + 5
    while not blocks and time.time() < limit:
        time.sleep(0.02)
    assert blocks
    window.reading.state = "paused"
    dialog = VoiceManagerDialog(window, window.config)
    dialog.setModal(True)
    dialog.show()
    QTest.keyClick(dialog, Qt.Key_F12)
    assert worker.wait(1500)
    assert window.reading.state == "idle"
    assert "Arrêt d'urgence" in window.status.text()
    dialog.close()
    window.close()


def test_help_pages_search_and_topics(app):
    from laplume.ui.dialogs.help_dialog import HelpDialog, load_guide
    keys = [key for key, _title, text in load_guide() if text]
    dialog = HelpDialog(None, topic="stop")
    assert dialog.topics.currentItem().text() == "Arrêt d'urgence"
    dialog.search.setText("graine")
    assert dialog.topics.currentItem().text() == "Créer une voix par description"
    dialog.search.setText("zzzz")
    assert not dialog.empty.isHidden()
    from laplume.ui.dialogs import voice_manager, voice_recorder, voice_studio
    for topic in (voice_manager.VoiceManagerDialog.HELP_TOPIC, voice_recorder.VoiceRecorderDialog.HELP_TOPIC,
                  voice_studio.VoiceStudioDialog.HELP_TOPIC, "personnages"):
        assert topic in keys


def test_tour_and_settings_tabs(app, user_dir):
    from laplume.ui.main_window import MainWindow
    window = MainWindow()
    window.show()
    panel = window.settings_panel
    assert [panel.tabs.tabText(i) for i in range(panel.tabs.count())] == ["Voix", "Lecture", "Affichage", "Système"]
    panel.chk_harmonize.setChecked(False)
    assert window.reading.params().harmonize is False
    panel.chk_harmonize.setChecked(True)
    assert window.reading.params().harmonize is True
    window.start_tour()
    tour = window._tour
    assert len(tour.steps) == 9
    for _ in range(9):
        assert window.rect().contains(tour.bubble.geometry())
        tour.go(1)
    assert not tour.isVisible()
    window.close()
