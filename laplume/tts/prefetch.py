"""Reading pipeline: passages are prepared while the current one is playing, so
there is no silence between them.

Neural voices can be slower than speech. For them a recorder thread works far
ahead (several passages at once when the engine can), and playback only starts
once the recorder can no longer be caught up.

Every interface update goes through Qt signals (never touch widgets here).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import queue
import threading
import time

from PySide6.QtCore import QThread, Signal

from laplume.core.segmentation import Segment

from .audio_cache import CACHE, segment_key
from .base import (EngineError, SynthRequest, add_pause, apply_gain, apply_speed, get_engine,
                   recording_request)
from .player import AudioPlayer
from .resolver import ReadingParams, VoiceResolver
from .emergency import register
from .voice_fx import postprocess_audio

log = logging.getLogger(__name__)

PREFETCH_AHEAD = 8        # segments prepared in advance for lightweight engines (Piper)
PREFETCH_AHEAD_HEAVY = 3  # smooth buffer for heavy GPU/CPU neural engines (Qwen/Kyutai/Pocket)
MAX_SILENT = 4            # consecutive failures before giving up
HORIZON_SECONDS = 600     # reading must be safe for this long before it starts
MAX_AHEAD_SECONDS = 3600  # recorded in advance (the disk cache holds about 3 hours)
MIN_BUFFER_SECONDS = 10
SAFETY = 0.85             # recording must finish within 85 % of the listening time
BATCH_WINDOW = 48         # how far ahead passages of one engine are grouped
SPEECH_SECONDS_PER_CHAR = 1 / 14
FIRST_BATCH = 8           # the first group is smaller, so that reading starts sooner
ONLINE_THREADS = 3        # online voices spend their time waiting for the network

# Measured recording cost of each engine (seconds per character), kept between readings.
_COST: dict[str, float] = {}
# Until an engine has been measured: a book must not wait for the first line of every character.
_TYPICAL_COST = {"piper": 0.004, "edge": 0.03, "pocket": 0.03, "kyutai": 0.04, "qwen_clone": 0.01}
_UNKNOWN_COST = 0.03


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
    recording = Signal(int, int, int)    # ready, total, seconds before playback (-1: already playing)

    def __init__(self, segments: list[Segment], start: int, resolver: VoiceResolver,
                 params: ReadingParams, player: AudioPlayer | None = None) -> None:
        super().__init__()
        self.segments = segments
        self.start_index = start
        self.current_index = start
        self.resolver = resolver
        self.params = params
        self.player = player or AudioPlayer()
        register(self)
        self._stop = threading.Event()
        self._discard = threading.Event()
        self.player.cancelled = self._stop
        self._resume = threading.Event()
        self._resume.set()
        self._offline = False        # after one network failure, stay on the local voice
        self._failures: dict[str, int] = {}        # consecutive failures of each local engine
        self._cond = threading.Condition()
        self._ready: dict[int, float] = {}         # recorded segment -> seconds of speech
        self._fallback_audio: dict[int, tuple] = {}   # read by a replacement voice: never cached
        self._errors: dict[int, str] = {}
        self._engines: list[str] = []
        self._online_index: dict[int, int] = {}       # passage -> online thread in charge of it
        self._buffered = False
        self._play_now = False
        self._batch_seconds = 0.0
        self._batch_limit = 99
        self._batches = 0
        self._waiting = False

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
        with self._cond:
            self._cond.notify_all()

    def discard(self) -> None:
        """Stop, and abandon the recording in progress too (another voice needs the engine now)."""
        self._discard.set()
        self.stop()

    def play_now(self) -> None:
        """Do not wait for the recording to be far enough ahead."""
        self._play_now = True
        with self._cond:
            self._cond.notify_all()

    @property
    def stopped(self) -> bool:
        """True once stop() was requested."""
        return self._stop.is_set()

    # ── Synthesis thread ─────────────────────────────────────────────────────
    def _voice_and_engine(self, index: int):
        voice = self.resolver.voice_for(self.segments[index])
        return voice, get_engine(voice.get("engine", "")) if voice else None

    def _raw_request(self, index: int) -> SynthRequest:
        _voice, engine = self._voice_and_engine(index)
        request = recording_request(engine, self.resolver.request_for(self.segments[index], self.params))
        request.stop, request.cancel = self._stop, self._discard
        return request

    def _record(self, index: int, voice: dict, engine):
        """Raw voice of one segment, from the cache or freshly synthesized; None when stopped."""
        if index in self._fallback_audio:
            return self._fallback_audio[index]
        request = self._raw_request(index)
        key = segment_key(voice, request)
        while True:
            cached = CACHE.get(key)
            if cached is not None:
                return cached
            busy = CACHE.begin_inflight(key)
            if busy is None:
                break
            while not busy.wait(0.2):
                if self._stop.is_set():
                    return None
        ticker = None
        if engine.slow and not self._buffered:
            ticker = _Ticker(self.status.emit, f"{engine.label} : génération du passage… {{s}} s")
        try:
            audio, sr = self._synthesize_online_safe(engine, voice, request)
            if len(audio) > 0:
                if request.used_fallback:
                    self._fallback_audio[index] = (audio, sr)
                else:
                    CACHE.put(key, audio, sr)
            return audio, sr
        finally:
            CACHE.end_inflight(key)
            if ticker:
                ticker.stop()
                self.status.emit("")

    def _synthesize(self, index: int):
        seg = self.segments[index]
        if not any(ch.isalnum() for ch in seg.text):
            return index, None, 0, ""
        if index in self._errors:
            return index, None, 0, self._errors[index]
        voice, engine = self._voice_and_engine(index)
        if not voice or not engine:
            return index, None, 0, "Aucune voix disponible : choisissez une voix dans les réglages."
        try:
            recorded = self._record(index, voice, engine)
            if recorded is None:
                return index, None, 0, ""
            audio, sr = recorded
            request = self.resolver.request_for(seg, self.params)
            if len(audio) > 0 and index not in self._fallback_audio:
                audio = apply_speed(engine, audio, sr, request)
            if len(audio) > 0:
                audio, sr = postprocess_audio(audio, sr, request.voice_fx, request.humanize, request.text,
                                              request.harmonize)
            audio = apply_gain(audio, request.volume)
            audio = add_pause(audio, sr, self.resolver.cinematic_pause(seg, self.params))
            return index, audio, sr, ""
        except EngineError as exc:
            return index, None, 0, str(exc)
        except Exception as exc:  # unexpected engine failure: keep reading
            log.exception("Synthèse impossible (segment %d)", index)
            return index, None, 0, f"Erreur de voix : {exc}"

    # ── Recorder thread (neural voices) ──────────────────────────────────────
    def _spoken(self, index: int) -> bool:
        return any(ch.isalnum() for ch in self.segments[index].text)

    def _mark(self, index: int, audio=None, sr: int = 0) -> None:
        seconds = 0.0
        if audio is not None and sr:
            request = self.resolver.request_for(self.segments[index], self.params)
            speed = float((request.voice_fx or {}).get("speed", 1))
            if getattr(self._voice_and_engine(index)[1], "speed_after", False):
                speed *= request.speed
            seconds = len(audio) / sr / speed + self.segments[index].pause
        with self._cond:
            self._ready[index] = seconds
            self._cond.notify_all()

    def _learn(self, engine, indices: list[int], seconds: float) -> None:
        """Remember how fast an engine records (*seconds* without the loading of its model)."""
        self._batch_seconds = seconds
        cost = seconds / max(1, sum(len(self.segments[i].text) for i in indices))
        _COST[engine.name] = 0.5 * _COST[engine.name] + 0.5 * cost if engine.name in _COST else cost

    def _claim_batch(self, first: int, engine) -> list[tuple]:
        """Up to a batch of (index, voice, request, key) not recorded yet, reserved for this thread."""
        size = min(getattr(engine, "batch_size", 1), self._batch_limit)
        if not self._batches:
            size = min(size, FIRST_BATCH)
        jobs: list[tuple] = []
        if size < 2:
            return jobs
        for index in range(first, min(len(self.segments), first + BATCH_WINDOW)):
            if index in self._ready or not self._spoken(index) or self._engines[index] != engine.name:
                continue
            voice, _ = self._voice_and_engine(index)
            request = self._raw_request(index)
            key = segment_key(voice, request)
            if CACHE.has(key) or CACHE.begin_inflight(key) is not None:
                continue
            jobs.append((index, voice, request, key))
            if len(jobs) >= size:
                break
        return jobs

    def _record_batch(self, engine, jobs: list[tuple]) -> None:
        try:
            began, loaded = time.monotonic(), getattr(engine, "loading_seconds", 0.0)
            clips = engine.synthesize_batch([(voice, request) for _i, voice, request, _k in jobs])
            self._learn(engine, [job[0] for job in jobs],
                        time.monotonic() - began - (getattr(engine, "loading_seconds", 0.0) - loaded))
            self._batches += 1
            for (index, _voice, _request, key), (audio, sr) in zip(jobs, clips):
                CACHE.put(key, audio, sr)
                self._mark(index, audio, sr)
        except EngineError as exc:
            if self._stop.is_set():
                return                          # abandoned on purpose
            # Usually not enough graphics memory: smaller groups, down to one by one.
            log.warning("Enregistrement groupé impossible (%d passages) : %s", len(jobs), exc)
            self._batch_limit = len(jobs) // 2
        finally:
            for job in jobs:
                CACHE.end_inflight(job[3])

    def _ahead_seconds(self) -> float:
        """Speech recorded without a hole after the passage being read."""
        total, index = 0.0, self.current_index
        while index in self._ready:
            total += self._ready[index]
            index += 1
        return total

    def _online_recorder(self, share: int) -> None:
        """One of the threads recording the online voices, while the others record the local ones."""
        for index in range(self.start_index, len(self.segments)):
            if self._stop.is_set():
                return
            engine = get_engine(self._engines[index])
            if not engine or not engine.online or not self._spoken(index):
                continue
            if self._online_index.setdefault(index, share) != share:
                continue
            while self._ahead_seconds() > MAX_AHEAD_SECONDS and not self._stop.wait(2.0):
                pass
            try:
                recorded = self._record(index, *self._voice_and_engine(index))
                if recorded is None:
                    return
                self._mark(index, *recorded)
            except Exception as exc:
                if self._stop.is_set():
                    return
                self._errors[index] = str(exc) if isinstance(exc, EngineError) else f"Erreur de voix : {exc}"
                self._mark(index)
            self._report()

    def _recorder(self) -> None:
        index = self.start_index
        while index < len(self.segments) and not self._stop.is_set():
            if index in self._ready:
                index += 1
                continue
            if self._ahead_seconds() > MAX_AHEAD_SECONDS:
                self._stop.wait(2.0)
                continue
            try:
                voice, engine = self._voice_and_engine(index)
                if engine and engine.online and self._spoken(index):
                    index += 1                  # left to the online threads
                    continue
                if not self._spoken(index) or not voice or not engine:
                    self._mark(index)
                    continue
                jobs = self._claim_batch(index, engine)
                if len(jobs) > 1:
                    self._record_batch(engine, jobs)
                    self._report()
                    continue
                for job in jobs:
                    CACHE.end_inflight(job[3])
                known = CACHE.has(segment_key(voice, self._raw_request(index)))
                began, loaded = time.monotonic(), getattr(engine, "loading_seconds", 0.0)
                recorded = self._record(index, voice, engine)
                if recorded is None:
                    return
                if not known and index not in self._fallback_audio:
                    self._learn(engine, [index],
                                time.monotonic() - began - (getattr(engine, "loading_seconds", 0.0) - loaded))
                self._mark(index, *recorded)
            except Exception as exc:
                if self._stop.is_set():
                    return
                log.warning("Enregistrement du passage %d impossible : %s", index, exc)
                self._errors[index] = str(exc) if isinstance(exc, EngineError) else f"Erreur de voix : {exc}"
                self._mark(index)
            self._report()

    def _seconds_to_wait(self, index: int) -> float:
        """0 when reading from *index* can no longer catch the recorder up."""
        listen = missing = buffered = 0.0
        hole = False
        for i in range(index, len(self.segments)):
            if i in self._ready:
                listen += self._ready[i]
                if not hole:
                    buffered += self._ready[i]
            else:
                hole = True
                chars = len(self.segments[i].text)
                listen += chars * SPEECH_SECONDS_PER_CHAR / max(0.25, self.params.speed) + self.segments[i].pause
                name = self._engines[i]
                missing += chars * _COST.get(name, _TYPICAL_COST.get(name, _UNKNOWN_COST))
            if listen >= HORIZON_SECONDS:
                break
        if not hole:
            return 0.0
        wait = max(0.0, missing - SAFETY * listen)
        if buffered < max(MIN_BUFFER_SECONDS, 1.5 * self._batch_seconds):
            wait = max(wait, self._batch_seconds, 1.0)
        return wait

    def _report(self) -> None:
        total = len(self.segments) - self.start_index
        eta = -1
        if self._waiting:
            seconds = self._seconds_to_wait(self.current_index)
            eta = max(1, int(seconds)) if self._batch_seconds else 0        # nothing measured yet: « préparation »
        self.recording.emit(len(self._ready), total, eta)

    def _wait_for_recording(self, index: int) -> None:
        """Hold playback until it can run without a break (or the user asks to start now)."""
        self.current_index = index
        self._waiting = True
        self._report()
        with self._cond:
            while not self._stop.is_set() and not self._play_now and self._seconds_to_wait(index) != 0:
                self._cond.wait(0.5)
        self._waiting = False
        self._report()

    def _synthesize_online_safe(self, engine, voice: dict, request):
        """Online voices occasionally refuse a passage: retry once, then read that
        passage with the local voice (through its own engine). After two failures
        in a row, stay on the local voice for the rest of the reading.
        Also falls back to bundled Piper if an optional local engine (Pocket/Kyutai) fails."""
        offline = self.resolver.catalog.offline_voice() if engine.online else None
        if not offline:
            failures = self.__dict__.setdefault("_failures", {})
            fallback = self.resolver.catalog.offline_voice()
            if fallback and fallback["engine"] == engine.name:
                fallback = None
            # After two failures in a row, do not lose time on the broken engine at every passage.
            if not fallback or failures.get(engine.name, 0) < 2:
                try:
                    result = engine.synthesize(voice, request)
                    failures[engine.name] = 0
                    return result
                except EngineError as exc:
                    if self._stop.is_set() or not fallback:
                        raise
                    failures[engine.name] = failures.get(engine.name, 0) + 1
                    log.warning("Moteur %s : %s", engine.name, exc)
            self.status.emit(f"Moteur {engine.label} indisponible : bascule vers {fallback['name']}.")
            request.used_fallback = True
            return get_engine(fallback["engine"]).synthesize(fallback, request)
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
        request.used_fallback = True
        return get_engine(offline["engine"]).synthesize(offline, request)

    def _has_online(self) -> bool:
        engines = [get_engine(name) for name in set(self._engines[self.start_index:]) if name]
        return any(engine and engine.online for engine in engines)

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
            if self._has_online() and not self._buffered:
                # Online voices (even of a single character) are I/O-bound: prepare 3 segments in parallel while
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
                    if self._buffered:
                        with self._cond:
                            while index not in self._ready and not self._stop.is_set():
                                self._cond.wait(0.5)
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
    def _needs_recording(self) -> bool:
        """True when any voice still to come is a neural one (the narrator or a single character)."""
        self._engines = [(self.resolver.voice_for(seg) or {}).get("engine", "") for seg in self.segments]
        engines = [get_engine(name) for name in set(self._engines[self.start_index:]) if name]
        return any(engine and (engine.heavy or engine.slow) for engine in engines)

    def run(self) -> None:
        self._buffered = self._needs_recording()
        if self._buffered:
            threading.Thread(target=self._recorder, daemon=True).start()
            if self._has_online():
                for share in range(ONLINE_THREADS):
                    threading.Thread(target=self._online_recorder, args=(share,), daemon=True).start()
            self._wait_for_recording(self.start_index)
        try:
            self._play_all()
        except EngineError as exc:          # sound output unavailable
            self.failed.emit(str(exc))
        finally:
            self._stop_background()

    def _stop_background(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        self.player.close()

    def _play_all(self) -> None:
        ahead = PREFETCH_AHEAD_HEAVY if self._buffered or self._is_heavy_main() else PREFETCH_AHEAD
        prepared: queue.Queue = queue.Queue(maxsize=ahead)
        producer = threading.Thread(target=self._producer, args=(prepared,), daemon=True)
        producer.start()
        silent = 0
        waited = 0
        played = False           # current_index was already handed to the player
        while not self._stop.is_set():
            try:
                item = prepared.get(timeout=0.5)
            except queue.Empty:
                following = self.current_index + (1 if played else 0)
                if (self._buffered and not self._play_now and following < len(self.segments)
                        and following not in self._ready):
                    # Caught up after all: one longer wait rather than a stop at every paragraph.
                    self._wait_for_recording(following)
                    played = False
                    continue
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
            played = True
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
        if not self._stop.is_set():
            self.reading_done.emit()
