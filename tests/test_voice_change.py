"""Changing the voice: the old one falls silent for good, and nothing is recorded for it any more."""
from __future__ import annotations

import os
import threading
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from laplume.core.segmentation import NARRATOR, Segment  # noqa: E402
from laplume.tts import audio_cache, prefetch  # noqa: E402
from laplume.tts.base import SynthRequest, recording_request  # noqa: E402
from laplume.tts.emergency import register, stop_everything  # noqa: E402
from laplume.tts.player import AudioPlayer  # noqa: E402
from laplume.tts.resolver import ReadingParams, VoiceResolver  # noqa: E402

SR = 8000


class Engine:
    label, slow, heavy, max_chars, batch_size = "E", False, False, 260, 1

    def __init__(self, name, online=False, delay=0.0):
        self.name, self.online, self.delay = name, online, delay
        self.requests, self.active, self.most = [], 0, 0
        self.lock = threading.Lock()

    def synthesize(self, voice, request):
        with self.lock:
            self.requests.append(request)
            self.active += 1
            self.most = max(self.most, self.active)
        time.sleep(self.delay)
        with self.lock:
            self.active -= 1
        return np.full(400, 0.3, dtype=np.float32), SR


class Catalog:
    voices = {"N": {"id": "N", "name": "N", "engine": "lent"}, "E": {"id": "E", "name": "E", "engine": "ligne"}}

    def get(self, vid):
        return self.voices.get(vid)

    def fast_voice(self):
        return self.voices["N"]

    def offline_voice(self):
        return None


class Player:
    def __init__(self):
        self.clips = 0

    def play(self, audio, sr):
        self.clips += 1

    def stop(self):
        pass

    close = stop


def _segments(speakers):
    return [Segment(f"Passage {i:02d}", i * 12, i * 12 + 10, speaker=who,
                    meta={"type": "narration" if who == NARRATOR else "dialogue", "speaker": who})
            for i, who in enumerate(speakers)]


def test_a_cancelled_player_never_speaks_again():
    player = AudioPlayer()
    player.cancelled = threading.Event()
    player.cancelled.set()
    began = time.monotonic()
    assert player.play(np.zeros(SR * 3, dtype=np.float32), SR) == 0
    assert time.monotonic() - began < 0.5


def test_a_new_voice_silences_the_others():
    class Source:
        stopped = False

        def stop(self):
            self.stopped = True

    old, new = Source(), Source()
    register(old)
    register(new)
    stop_everything(keep=new)
    assert old.stopped and not new.stopped


def test_speed_is_applied_after_the_recording():
    engine = Engine("x")
    engine.speed_after = True
    assert recording_request(engine, SynthRequest("a", speed=1.5)).speed == 1.0
    engine.speed_after = False
    assert recording_request(engine, SynthRequest("a", speed=1.5)).speed == 1.5


@pytest.mark.parametrize("mixed", [True, False])
def test_online_lines_are_recorded_in_parallel(monkeypatch, mixed):
    local, online = Engine("lent"), Engine("ligne", online=True, delay=0.05)
    local.slow = local.heavy = mixed
    monkeypatch.setattr(prefetch, "CACHE", audio_cache.AudioCache())
    monkeypatch.setattr(prefetch, "get_engine", lambda name: {"lent": local, "ligne": online}.get(name))
    monkeypatch.setattr(prefetch, "MIN_BUFFER_SECONDS", 0.0)
    prefetch._COST.clear()
    player = Player()
    worker = prefetch.ReadingWorker(
        _segments([NARRATOR, "Lunia"] * 6), 0, VoiceResolver(Catalog(), "N", character_voices={"Lunia": "E"}),
        ReadingParams(emotion_mode=False), player)
    worker.run()
    prefetch._COST.clear()
    assert player.clips == 12
    assert len(online.requests) == len(local.requests) == 6       # nothing recorded twice
    assert online.most >= 2


class Stream:
    """Sound output that notices two threads using it, or a use after it was closed."""

    opened, faults = [], []

    def __init__(self, **_options):
        self.active, self.busy, self.heard = True, False, []
        Stream.opened.append(self)

    def start(self):
        pass

    def write(self, data):
        if self.busy or not self.active:
            Stream.faults.append("write")
        self.busy = True
        time.sleep(len(data) / SR)
        self.heard.append(round(float(data[0, 0]), 1))
        if not self.active:
            Stream.faults.append("closed while writing")
        self.busy = False

    def abort(self):
        self.active = False

    close = abort


@pytest.fixture()
def sound(monkeypatch):
    import sounddevice
    monkeypatch.setattr(sounddevice, "OutputStream", Stream)
    Stream.opened, Stream.faults = [], []
    return Stream


def test_listening_to_the_next_voice_replaces_the_previous_one(sound):
    player = AudioPlayer()
    threads = []
    for level in (0.1, 0.2, 0.3, 0.4, 0.5):               # five created voices, clicked quickly
        threads.append(player.start(np.full(SR // 2, level, dtype=np.float32), SR))
        time.sleep(0.12)
    for thread in threads:
        thread.join(3)
    assert not sound.faults
    heard = [level for stream in sound.opened for level in stream.heard]
    assert heard == sorted(heard)                         # an older voice never comes back
    assert heard.count(0.5) == 10 and heard.count(0.1) <= 4


def test_stop_and_close_from_another_thread_are_safe(sound):
    player = AudioPlayer()
    for _ in range(5):
        thread = player.start(np.full(SR, 0.2, dtype=np.float32), SR)
        time.sleep(0.07)
        player.close()
        thread.join(1)
        assert not thread.is_alive()
    stopped = player.start(np.full(SR, 0.2, dtype=np.float32), SR)
    player.stop()
    stopped.join(0.5)
    assert not stopped.is_alive() and not sound.faults


def test_a_thread_is_kept_until_it_has_really_ended(app):
    from PySide6.QtCore import QThread

    from laplume.tts import threads

    class Slow(QThread):
        def run(self):
            time.sleep(0.2)

    slow = Slow()
    slow.start()
    threads.keep_until_finished(slow)
    assert slow in threads._KEPT
    threads.wait_for_all(2000)
    other = Slow()
    threads.keep_until_finished(other)                    # never started: nothing to keep
    assert slow not in threads._KEPT and other not in threads._KEPT


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_chosen_voice_replaces_the_narrator_of_the_book(app, user_dir, monkeypatch):
    from types import SimpleNamespace

    from laplume.ui.main_window import MainWindow
    window = MainWindow()
    monkeypatch.setattr(window.reading, "preload", lambda: None)
    voices = [v["id"] for v in window.catalog.all_voices()] if hasattr(window.catalog, "all_voices") else \
        ["EDGE::fr-FR-DeniseNeural", "EDGE::fr-FR-HenriNeural"]
    old, new = voices[0], voices[1]
    window.book = window.reading.book = SimpleNamespace(path="livre.txt", segments=[])
    window.config.book_meta("livre.txt")["narrator_voice"] = old
    calls = []

    class Worker:
        def discard(self):
            calls.append("discard")

        def stop(self):
            pass

        def isRunning(self):
            return False

    window.reading._worker = Worker()
    window._set_voice("selected_voice", new)
    assert calls == ["discard"]
    line = Segment("Il pleut.", 0, 9, speaker=NARRATOR, meta={"type": "narration", "speaker": NARRATOR})
    assert window.reading.resolver().voice_for(line)["id"] == new
    window.reading._worker = window.book = window.reading.book = None
    window.close()
