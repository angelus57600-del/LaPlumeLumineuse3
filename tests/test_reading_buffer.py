"""Uninterrupted reading with slow voices, and the volume of each voice."""
from __future__ import annotations

import os
import time

import numpy as np
import pytest
from PySide6.QtCore import Qt

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from laplume.core.segmentation import NARRATOR, Segment  # noqa: E402
from laplume.tts import audio_cache, prefetch  # noqa: E402
from laplume.tts.base import EngineError  # noqa: E402
from laplume.tts.resolver import ReadingParams, VoiceResolver  # noqa: E402
from laplume.tts.voice_fx import VoiceTransform, combine_fx, postprocess_audio  # noqa: E402

SR = 8000


class SlowEngine:
    """Records four times slower than speech, alone or in groups."""

    name, label, online, slow, heavy, max_chars = "lent", "Lent", False, True, True, 260
    batch_size = 1

    def __init__(self):
        self.batches = []

    def synthesize(self, voice, request):
        time.sleep(0.08)
        return np.full(int(SR * 0.02), 0.3, dtype=np.float32), SR

    def synthesize_batch(self, jobs):
        self.batches.append(len(jobs))
        if len(jobs) > 2:
            raise EngineError("CUDA out of memory")
        return [self.synthesize(*job) for job in jobs]


class Player:
    """Records when each clip starts and how long it lasts."""

    def __init__(self):
        self.clips = []

    def play(self, audio, sr):
        self.clips.append((time.monotonic(), len(audio) / sr))
        time.sleep(len(audio) / sr)
        return 1.0

    def stop(self):
        pass

    close = stop


class Catalog:
    voices = {"V": {"id": "V", "name": "V", "engine": "lent"},
              "S": {"id": "S", "name": "★ S", "engine": "lent", "studio_fx": {"pitch_semitones": 4.0}}}

    def get(self, vid):
        return self.voices.get(vid)

    def fast_voice(self):
        return self.voices["V"]

    def offline_voice(self):
        return None


@pytest.fixture()
def reading(monkeypatch):
    engine = SlowEngine()
    cache = audio_cache.AudioCache()
    monkeypatch.setattr(prefetch, "CACHE", cache)
    monkeypatch.setattr(prefetch, "get_engine", lambda name: engine)
    monkeypatch.setattr(prefetch, "MIN_BUFFER_SECONDS", 0.0)
    monkeypatch.setattr(prefetch, "SPEECH_SECONDS_PER_CHAR", 0.002)
    prefetch._COST.clear()
    prefetch._WARM.clear()

    def make(count=10):
        segments = [Segment(f"Passage {i:02d}", i * 12, i * 12 + 10, speaker=NARRATOR,
                            meta={"type": "narration", "speaker": NARRATOR}) for i in range(count)]
        player = Player()
        worker = prefetch.ReadingWorker(segments, 0, VoiceResolver(Catalog(), "V"),
                                        ReadingParams(emotion_mode=False), player)
        return worker, player, engine
    yield make
    prefetch._COST.clear()
    prefetch._WARM.clear()


def test_slow_voice_is_read_without_stops(reading):
    worker, player, _ = reading()
    reports = []
    worker.recording.connect(lambda n, t, eta: reports.append((n, t, eta)),
                             Qt.DirectConnection)
    worker.run()
    assert len(player.clips) == 10
    gaps = [b[0] - a[0] - a[1] for a, b in zip(player.clips, player.clips[1:])]
    assert max(gaps) < 0.075, gaps             # one passage takes 0.08 s to record
    assert any(eta >= 0 for *_, eta in reports) and reports[-1][2] == -1


def test_play_now_starts_before_the_end_of_the_recording(reading):
    worker, player, _ = reading()
    began = time.monotonic()
    worker.play_now()
    worker.run()
    assert len(player.clips) == 10 and player.clips[0][0] - began < 0.5


def test_batches_shrink_when_graphics_memory_is_short(reading):
    worker, player, engine = reading()
    engine.batch_size = 8
    worker.run()
    assert engine.batches[:3] == [8, 4, 2] and max(engine.batches[2:]) == 2
    assert len(player.clips) == 10


def test_stop_while_waiting_ends_quickly(reading):
    worker, player, _ = reading(200)
    worker.start()
    time.sleep(0.3)
    worker.stop()
    assert worker.wait(2000) and not player.clips
    time.sleep(0.2)          # let its recorder thread finish the current passage


def test_fallback_voice_is_not_cached_as_the_chosen_voice(reading, monkeypatch):
    worker, player, engine = reading(4)
    calls = []

    class Broken(SlowEngine):
        name = "casse"

        def synthesize(self, voice, request):
            calls.append(1)
            raise EngineError("en panne")

    broken = Broken()
    monkeypatch.setattr(prefetch, "get_engine", lambda name: engine if name == "secours" else broken)
    monkeypatch.setattr(Catalog, "offline_voice", lambda self: {"id": "F", "name": "F", "engine": "secours"})
    worker.run()
    assert len(player.clips) == 4 and len(calls) == 2
    assert not prefetch.CACHE._items


def _level(volume, humanize):
    t = np.arange(SR, dtype=np.float32) / SR
    voice = 0.2 * np.sin(2 * np.pi * 200 * t).astype(np.float32)
    audio, _ = postprocess_audio(voice, SR, {"volume_pct": volume}, humanize, "Bonjour")
    return float(np.sqrt(np.mean(audio ** 2)))


@pytest.mark.parametrize("humanize", ["off", "naturel"])
def test_voice_volume_is_heard(humanize):
    normal = _level(100, humanize)
    assert _level(50, humanize) == pytest.approx(normal / 2, rel=0.05)
    assert _level(200, humanize) > normal * 1.7


def test_volume_keeps_the_effects_of_a_studio_voice():
    studio = {"pitch_semitones": 4.0, "reverb": 30}
    fx = combine_fx(studio, {"volume_pct": 60})
    assert (fx.pitch_semitones, fx.reverb, fx.volume_pct) == (4.0, 30, 60)
    assert combine_fx(studio, {"pitch_semitones": -2.0}).reverb == 0
    seg = Segment("Salut", 0, 5, speaker="Mistys", meta={"type": "dialogue", "speaker": "Mistys"})
    resolver = VoiceResolver(Catalog(), "V", character_voices={"Mistys": "S"},
                             character_fx={"Mistys": {"volume_pct": 60}})
    assert resolver.fx_for(seg).pitch_semitones == 4.0


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_character_sheet_volume_sliders(app, user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    from laplume.ui.dialogs.character_sheet import CharacterSheetDialog
    dlg = CharacterSheetDialog(None, {"Lyria": {"count": 2, "gender": "F"}, "Elian": {"count": 1, "gender": ""}},
                               VoiceCatalog(Config()), {}, "fr", "Livre")
    dlg._volumes["Lyria"].slider.setValue(140)
    dlg.narr_volume.slider.setValue(70)
    assert dlg.character_fx() == {"Lyria": VoiceTransform(volume_pct=140).to_dict()}
    assert dlg.narrator_fx()["volume_pct"] == 70
    # An effect keeps the volume; the panel and the table show the same value.
    combo = dlg._fx_combos["Lyria"]
    combo.setCurrentIndex(combo.findData("Voix intérieure / Télépathie"))
    dlg.fx_editor.slider_volume.setValue(120)
    assert dlg._volumes["Lyria"].slider.value() == 120
    assert dlg.character_fx()["Lyria"]["volume_pct"] == 120
    assert dlg.character_fx()["Lyria"]["reverb"] == 60
    assert combo.currentData() == "Voix intérieure / Télépathie"
    dlg.close()


def test_loading_bars_are_visible(app, user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    from laplume.ui.dialogs.voice_studio import VoiceStudioDialog
    from laplume.ui.main_window import MainWindow
    window = MainWindow()
    window.show()
    window._on_recording(3, 10, 90)
    assert window.recording_bar.isVisible() and window.btn_play_now.isVisible()
    assert window.recording_bar.height() >= 20 and "3 / 10" in window.recording_bar.text()
    window._on_recording(4, 10, -1)
    assert not window.btn_play_now.isVisible()
    window._on_recording(10, 10, -1)
    assert not window.recording_row.isVisible()
    cfg = Config()
    studio = VoiceStudioDialog(None, cfg, VoiceCatalog(cfg))
    studio.show()
    studio._start_progress("Création de la voix", 30)
    assert studio.progress.isVisible() and studio.progress.height() >= 20
    studio._on_ai_design_ready([(np.zeros(0, dtype=np.float32), 24000)] * 3)
    assert studio.combo_variant.count() == 3 and studio.combo_variant.isEnabled()
    assert studio.progress.value() == 100
    studio.close()
    window.close()


def test_recorder_offers_computer_sound_and_asks_for_consent(app, user_dir, monkeypatch):
    from laplume.storage.config import Config
    from laplume.ui.dialogs import voice_recorder

    class FakeStream:
        samplerate = 48000

        def __init__(self, device_id, keep):
            self.keep = keep

        def start(self):
            t = np.arange(96000, dtype=np.float32) / 48000
            self.keep(0.3 * np.sin(2 * np.pi * 220 * t))

        def stop(self):
            pass

        close = stop

    asked = []
    monkeypatch.setattr(voice_recorder, "output_sources", lambda: [("Casque", "{id}")])
    monkeypatch.setattr(voice_recorder, "LoopbackStream", FakeStream)
    monkeypatch.setattr(voice_recorder.QMessageBox, "information", lambda *a: asked.append(a[1]))
    dlg = voice_recorder.VoiceRecorderDialog(None, Config())
    dlg.combo_mic.setCurrentIndex(dlg.combo_mic.count() - 1)
    dlg._toggle_record()
    assert asked == ["Accord requis"] and not dlg._recording
    dlg.chk_consent.setChecked(True)
    dlg._toggle_record()
    dlg._toggle_record()
    assert len(dlg._audio) == 2 * voice_recorder.RECORD_SR and dlg.btn_save.isEnabled()
    dlg.close()


def test_device_formats_become_mono_float():
    from laplume.tts.loopback import decode_frames
    stereo = np.array([[0.5, 0.0], [-0.5, -0.5]], dtype=np.float32)
    assert np.allclose(decode_frames(stereo.tobytes(), 2, 32, True), [0.25, -0.5])
    assert np.allclose(decode_frames((stereo * 32768).astype("<i2").tobytes(), 2, 16, False), [0.25, -0.5])


def test_voice_prompt_is_precise_and_keeps_user_text():
    from laplume.tts.voice_design import FREE_TYPE, build_voice_description, build_voice_prompt
    picks = ("Féminine", "Enfant", "Aiguë", "Naturel", "Joyeux")
    auto = build_voice_description(*picks)
    prompt = build_voice_prompt(*picks, auto)
    assert "female" in prompt and "8 years old" in prompt and "enfant" not in prompt
    assert build_voice_prompt(*picks, "Zozote un peu.").endswith("Zozote un peu.")
    assert build_voice_prompt(FREE_TYPE, *picks[1:], "Un ogre.") == "Un ogre."


def test_reading_engine_of_a_cloned_voice_can_change(app, user_dir, tmp_path, monkeypatch):
    from laplume.storage.config import Config
    from laplume.tts import catalog as catalog_module
    from laplume.ui.dialogs.voice_studio import VoiceStudioDialog
    monkeypatch.setattr(catalog_module, "has_nvidia_gpu", lambda: True)
    wav = tmp_path / "jack.wav"
    wav.write_bytes(b"x")
    cfg = Config()
    cfg.custom_voices("pocket").append({"id": "POCKET::jack", "name": "Jack", "engine": "pocket",
                                        "language": "fr", "speaker_wav": str(wav), "is_custom": True})
    cat = catalog_module.VoiceCatalog(cfg)
    studio = VoiceStudioDialog(None, cfg, cat, initial_voice_id="POCKET::jack")
    assert studio.combo_read_engine.isEnabled() and studio.combo_read_engine.currentData() == "pocket"
    studio.combo_read_engine.setCurrentIndex(studio.combo_read_engine.findData("qwen_clone"))
    studio._change_read_engine(0)
    assert cat.get("POCKET::jack")["engine"] == "qwen_clone" and not cfg.custom_voices("pocket")
    assert studio.combo_base.currentData() == "POCKET::jack"
    # A description written by the user survives a change of selector.
    studio.ai_desc_edit.setPlainText("Zozote un peu.")
    studio.combo_ai_age.setCurrentText("Enfant")
    assert studio.ai_desc_edit.toPlainText() == "Zozote un peu."
    studio.close()
