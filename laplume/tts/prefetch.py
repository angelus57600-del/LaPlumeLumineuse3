"""Reading pipeline: a synthesis thread prepares the next 2 segments while the
current one is playing, so there is no silence between segments.

Every interface update goes through Qt signals (never touch widgets here).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import queue
import threading
import time
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from laplume.core.segmentation import Segment

from .audio_cache import CACHE, cache_key
from .base import EngineError, add_pause, finish_audio, get_engine
from .player import AudioPlayer
from .resolver import ReadingParams, VoiceResolver
from .voice_fx import VoiceTransform, postprocess_audio

log = logging.getLogger(__name__)

PREFETCH_AHEAD = 8        # segments prepared in advance for lightweight engines (Piper)
PREFETCH_AHEAD_HEAVY = 3  # smooth buffer for heavy GPU/CPU neural engines (Qwen/Kyutai/Pocket)
MAX_SILENT = 4            # consecutive failures before giving up


class _Ticker:
    """Emits a status message every second while a slow task runs."""

    def __init__(self, emit, template: str) -> None:
        self._emit, self._template = emit, template
        self._done = threading.Event()
        self._start = time.monotonic()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while not self._done.wait(1.0):
            self._emit(self._template.format(s=int(time.monotonic() - self._start)))

    def stop(self) -> None:
        self._done.set()


class ReadingWorker(QThread):
    """Plays segments from *start* to the end of the book."""

    segment_started = Signal(int)
    reading_done = Signal()
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, segments: list[Segment], start: int, resolver: VoiceResolver,
                 params: ReadingParams, player: AudioPlayer | None = None) -> None:
        super().__init__()
        self.segments = segments
        self.start_index = start
        self.current_index = start
        self.resolver = resolver
        self.params = params
        self.player = player or AudioPlayer()
        self._stop = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._offline = False        # after one network failure, stay on the local voice

    # ── Control (called from the GUI thread) ─────────────────────────────────
    def pause(self) -> None:
        """Pause after cutting the current clip; resume restarts that segment."""
        self._resume.clear()
        self.player.stop()

    def resume(self) -> None:
        """Continue reading."""
        self._resume.set()

    def stop(self) -> None:
        """Stop for good; the thread ends shortly after."""
        self._stop.set()
        self._resume.set()
        self.player.stop()

    @property
    def stopped(self) -> bool:
        """True once stop() was requested."""
        return self._stop.is_set()

    # ── Synthesis thread ─────────────────────────────────────────────────────
    def _synthesize(self, index: int):
        seg = self.segments[index]
        if not any(ch.isalnum() for ch in seg.text):
            return index, None, 0, ""
        voice = self.resolver.voice_for(seg)
        engine = get_engine(voice.get("engine", "")) if voice else None
        if not voice or not engine:
            return index, None, 0, "Aucune voix disponible : choisissez une voix dans les réglages."
        request = self.resolver.request_for(seg, self.params)
        request.stop = self._stop
        fx_tag = VoiceTransform.from_dict(request.voice_fx).cache_tag(request.humanize)
        key = cache_key(voice["id"], request.text, request.speed, request.pitch, request.emotion, fx_tag)
        cached = CACHE.get(key)
        if cached is None:
            wait_event = CACHE.begin_inflight(key)
            if wait_event is not None:
                while not wait_event.wait(0.2):
                    if self._stop.is_set():
                        return index, None, 0, ""
                cached = CACHE.get(key)
        else:
            wait_event = None
        if cached is not None:
            audio, sr = cached
            audio = finish_audio(audio, self.params.volume)
            audio = add_pause(audio, sr, self.resolver.cinematic_pause(seg, self.params))
            return index, audio, sr, ""
        # If we waited on an in-flight preloader that failed, claim inflight ourselves
        if wait_event is not None:
            CACHE.begin_inflight(key)
        ticker = None
        if engine.slow:
            template = f"{engine.label} : génération du passage… {{s}} s"
            ticker = _Ticker(self.status.emit, template)
        try:
            synth_req = self.resolver.request_for(seg, self.params)
            synth_req.volume = 1.0
            synth_req.stop = self._stop
            audio, sr = self._synthesize_online_safe(engine, voice, synth_req)
            if len(audio) > 0:
                audio, sr = postprocess_audio(audio, sr, synth_req.voice_fx, synth_req.humanize, synth_req.text)
            if len(audio) > 0:
                CACHE.put(key, audio, sr)
            audio = finish_audio(audio, self.params.volume)
            audio = add_pause(audio, sr, self.resolver.cinematic_pause(seg, self.params))
            return index, audio, sr, ""
        except EngineError as exc:
            return index, None, 0, str(exc)
        except Exception as exc:  # unexpected engine failure: keep reading
            log.exception("Synthèse impossible (segment %d)", index)
            return index, None, 0, f"Erreur de voix : {exc}"
        finally:
            CACHE.end_inflight(key)
            if ticker:
                ticker.stop()
                self.status.emit("")

    def _synthesize_online_safe(self, engine, voice: dict, request):
        """Online voices occasionally refuse a passage: retry once, then read that
        passage with the local voice (through its own engine). After two failures
        in a row, stay on the local voice for the rest of the reading.
        Also falls back to bundled Piper if an optional local engine (Pocket/Kyutai) fails."""
        offline = self.resolver.catalog.offline_voice() if engine.online else None
        if not offline:
            try:
                return engine.synthesize(voice, request)
            except EngineError:
                if self._stop.is_set() or engine.name == "piper":
                    raise
                fallback = self.resolver.catalog.offline_voice()
                if fallback and fallback["engine"] != engine.name:
                    self.status.emit(f"Moteur {engine.label} indisponible : bascule vers {fallback['name']}.")
                    return get_engine(fallback["engine"]).synthesize(fallback, request)
                raise
        if not self._offline:
            for _attempt in range(2):
                try:
                    result = engine.synthesize(voice, request)
                    self._online_failures = 0
                    return result
                except EngineError:
                    if self._stop.is_set():
                        raise
            self._online_failures = getattr(self, "_online_failures", 0) + 1
            if self._online_failures >= 2:
                self._offline = True
                self.status.emit("La voix en ligne ne répond plus : lecture avec une voix locale.")
        return get_engine(offline["engine"]).synthesize(offline, request)

    def _is_online_main(self) -> bool:
        voice = self.resolver.main_voice()
        engine = get_engine(voice.get("engine", "")) if voice else None
        return bool(engine and engine.online)

    def _put_item(self, out: queue.Queue, item) -> bool:
        while not self._stop.is_set():
            try:
                out.put(item, timeout=0.5)
                return True
            except queue.Full:
                continue
        return False

    def _producer(self, out: queue.Queue) -> None:
        indices = range(self.start_index, len(self.segments))
        try:
            if self._is_online_main():
                # Online voices are I/O-bound: prepare 3 segments in parallel while
                # delivering them strictly in order so the playback queue never runs dry.
                pending: list = []
                with ThreadPoolExecutor(max_workers=3) as pool:
                    for index in indices:
                        if self._stop.is_set():
                            break
                        pending.append(pool.submit(self._synthesize, index))
                        if len(pending) >= 3:
                            if not self._put_item(out, pending.pop(0).result()):
                                break
                    for fut in pending:
                        if self._stop.is_set():
                            break
                        if not self._put_item(out, fut.result()):
                            break
            else:
                for index in indices:
                    if self._stop.is_set():
                        break
                    if not self._put_item(out, self._synthesize(index)):
                        break
        except Exception as exc:
            log.exception("Erreur dans le thread de préparation audio")
            self._put_item(out, (self.current_index, None, 0, f"Erreur de préparation : {exc}"))
        finally:
            while True:
                try:
                    out.put(None, timeout=0.5)
                    return
                except queue.Full:
                    if self._stop.is_set():
                        return

    def _is_heavy_main(self) -> bool:
        voice = self.resolver.main_voice()
        engine = get_engine(voice.get("engine", "")) if voice else None
        return bool(engine and (engine.heavy or engine.slow))

    # ── Playback loop ────────────────────────────────────────────────────────
    def run(self) -> None:
        ahead = PREFETCH_AHEAD_HEAVY if self._is_heavy_main() else PREFETCH_AHEAD
        prepared: queue.Queue = queue.Queue(maxsize=ahead)
        producer = threading.Thread(target=self._producer, args=(prepared,), daemon=True)
        producer.start()
        silent = 0
        waited = 0
        while not self._stop.is_set():
            try:
                item = prepared.get(timeout=0.5)
            except queue.Empty:
                waited += 1
                if waited >= 2 and waited % 2 == 0:
                    self.status.emit(f"Génération du passage suivant… {waited // 2} s")
                continue
            if waited >= 2:
                self.status.emit("")
            waited = 0
            if item is None:
                break
            index, audio, sr, error = item
            self.current_index = index
            self.segment_started.emit(index)
            if error:
                silent += 1
                self.status.emit(error)
                if silent >= MAX_SILENT or "pas encore installé" in error or "introuvable" in error:
                    self.failed.emit(error)
                    return
                continue
            silent = 0
            if audio is None or len(audio) == 0:
                continue
            while not self._stop.is_set():
                self._resume.wait()
                if self._stop.is_set():
                    break
                self.player.play(audio, sr)
                if self._resume.is_set():   # finished normally (not paused mid-clip)
                    break
        producer.join(timeout=1.0)
        self.player.close()
        if not self._stop.is_set():
            self.reading_done.emit()
