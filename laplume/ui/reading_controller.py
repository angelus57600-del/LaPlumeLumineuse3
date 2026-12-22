"""Reading state machine: play, pause, stop, seek, live speed, live AI reading.

The widgets never talk to workers directly: they call this controller and
listen to its signals. Workers report through Qt signals only.
"""
from __future__ import annotations

import bisect
import logging

from PySide6.QtCore import QObject, QTimer, Signal

from laplume.core.book import LoadedBook
from laplume.core.segmentation import CLONED_VOICE_SEGMENT_CHARS, Segment, segment_at, split_segments
from laplume.storage.config import Config
from laplume.tts.audio_cache import BookPreloader
from laplume.tts.base import get_engine
from laplume.tts.catalog import VoiceCatalog
from laplume.tts.emergency import register
from laplume.tts.live_reading import LiveReadingPreparer
from laplume.tts.prefetch import ReadingWorker
from laplume.tts.preload import VoicePreloader
from laplume.tts.resolver import ReadingParams, VoiceResolver
from laplume.tts.voice_fx import combine_fx

log = logging.getLogger(__name__)

IDLE, PLAYING, PAUSED, PREPARING = "idle", "playing", "paused", "preparing"
RESTART_DELAY_MS = 400


class ReadingController(QObject):
    """Owns the reading worker and the live-reading preparer."""

    state_changed = Signal(str)
    segment_changed = Signal(int, int, int)       # start, end, base index
    position_changed = Signal(int, int)           # base index, total
    status = Signal(str)
    error = Signal(str)
    engine_needed = Signal(str)                   # engine name to install
    book_finished = Signal()
    live_changed = Signal(bool)
    recording = Signal(int, int, int)             # ready, total, seconds before playback (-1: playing)

    def __init__(self, config: Config, catalog: VoiceCatalog) -> None:
        super().__init__()
        self.config, self.catalog = config, catalog
        self.book: LoadedBook | None = None
        self.base: list[Segment] = []
        self.playback: list[Segment] = []
        self.index = 0                # base segment index
        self.state = IDLE
        self.live = False
        self._live_segments: list[Segment] | None = None
        self._worker: ReadingWorker | None = None
        self._preparer: LiveReadingPreparer | None = None
        self._preloader: BookPreloader | None = None
        self._generation = 0
        self._zombies: list = []      # threads still finishing after a stop (kept alive)
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(RESTART_DELAY_MS)
        self._restart_timer.timeout.connect(self._restart_now)
        register(self)

    # ── Settings ─────────────────────────────────────────────────────────────
    def params(self) -> ReadingParams:
        """Current reading parameters from the configuration."""
        return ReadingParams(speed=int(self.config.get("speed", 100)) / 100.0,
                             volume=int(self.config.get("volume", 95)) / 100.0,
                             emotion_mode=bool(self.config.get("emotion_mode", True)),
                             cinematic_mode=bool(self.config.get("cinematic_mode", False)),
                             language=self.config.get("ui_language", "fr"),
                             harmonize=bool(self.config.get("harmonize", True)))

    def resolver(self) -> VoiceResolver:
        """Voice resolver built from the current voice settings and per-book character choices."""
        main = self.catalog.default_voice(self.config.get("ui_language", "fr"))
        meta = self.config.book_meta(self.book.path) if self.book else {}
        return VoiceResolver(
            self.catalog,
            main["id"] if main else "",
            self.config.get("voice_male_id", ""),
            self.config.get("voice_female_id", ""),
            narrator_id=meta.get("narrator_voice", ""),
            character_voices=meta.get("character_voices", {}),
            character_genders=meta.get("character_genders", {}),
            character_merges=meta.get("character_merges", {}),
            character_ignored=set(meta.get("character_ignored", [])),
            language=self.config.get("ui_language", "fr"),
            narrator_fx=combine_fx(self.config.get("voice_fx", {}), meta.get("narrator_fx")).to_dict(),
            character_fx=meta.get("character_fx", {}),
            humanize=self.config.get("humanize", "off"),
        )

    def settings_changed(self, immediate: bool = False) -> None:
        """Speed, volume, voice or interpretation changed: always applies.

        Voice switches restart immediately; slider drags are debounced by
        RESTART_DELAY_MS so dragging speed/volume does not restart repeatedly.
        """
        self._live_segments = None
        if self.state == PLAYING:
            if immediate:
                self._restart_timer.stop()
                self._restart_now()
            else:
                self._restart_timer.start()
        elif self.state in (PAUSED, PREPARING):
            self.stop()
        elif self.state == IDLE and self.base:
            self.pregenerate()

    def preload(self) -> None:
        """Load the main voice in the background (start-up, voice change)."""
        voice = self.resolver().main_voice()
        if not voice or self.catalog.needs_install(voice):
            return
        loader = VoicePreloader(voice)
        loader.status.connect(lambda msg: self.state == IDLE and self.status.emit(msg))
        self._keep_alive_until_done(loader)
        loader.start()

    def _keep_alive_until_done(self, thread) -> None:
        self._zombies.append(thread)
        thread.finished.connect(lambda t=thread: t in self._zombies and self._zombies.remove(t))

    # ── Book ─────────────────────────────────────────────────────────────────
    def set_book(self, book: LoadedBook | None, start_index: int = 0) -> None:
        """Load a new book (stops the current reading)."""
        self.stop()
        self.book = book
        self.base = book.segments if book else []
        self.index = min(max(0, start_index), max(0, len(self.base) - 1))
        self._live_segments = None
        if self.live:
            self.live = False
            self.live_changed.emit(False)
        if self.base:
            seg = self.base[self.index]
            self.segment_changed.emit(seg.start, seg.end, self.index)
            self.pregenerate()

    def pregenerate(self) -> None:
        """Pre-generate upcoming segments in the background so Play is instant."""
        self._stop_preloader()
        if not self.base or self.state != IDLE:
            return
        resolver = self.resolver()
        main = resolver.main_voice()
        if not main or not self.catalog.is_usable(main):
            return
        segments = self._playback_segments(resolver)
        starts = [s.start for s in segments]
        start = min(bisect.bisect_left(starts, self.base[self.index].start), max(0, len(segments) - 1))
        main_engine = get_engine(main["engine"])
        if main["engine"] == "kyutai":
            limit = 1
        elif self.catalog.is_slow(main["id"]) or bool(main_engine and main_engine.heavy):
            limit = 2
        else:
            limit = 8
        loader = BookPreloader(segments, max(0, start), resolver, self.params(), limit=limit)
        loader.progress.connect(lambda done, total, l=loader: l is self._preloader and self.state == IDLE
                                and self.status.emit(f"Pré-génération des voix… {done}/{total} passages prêts"))
        loader.finished_batch.connect(lambda done, l=loader: l is self._preloader and self.state == IDLE
                                      and self.status.emit(f"Prêt ({done} passages préchargés) — Espace pour lire."))
        self._preloader = loader
        loader.start()

    def _stop_preloader(self) -> None:
        if self._preloader:
            loader = self._preloader
            self._preloader = None
            loader.stop()
            self._keep_alive(loader)

    # ── Transport ────────────────────────────────────────────────────────────
    def toggle(self) -> None:
        """Space bar: play / pause / resume."""
        if self.state == PLAYING:
            if self._worker:
                self._worker.pause()
            self._set_state(PAUSED)
        elif self.state == PAUSED and self._worker:
            self._worker.resume()
            self._set_state(PLAYING)
        elif self.state == IDLE:
            self.play(self.index)

    def play_now(self) -> None:
        """Start without waiting for the recording to be far enough ahead."""
        if self._worker:
            self._worker.play_now()

    def play(self, base_index: int | None = None) -> None:
        """Start reading from a base segment index."""
        if not self.base:
            self.status.emit("Ouvrez d'abord un livre.")
            return
        if base_index is not None:
            self.index = min(max(0, base_index), len(self.base) - 1)
        resolver = self.resolver()
        main = resolver.main_voice()
        if not main:
            self._set_state(IDLE)
            self.error.emit("Aucune voix n'est disponible. Installez une voix depuis « Gérer les voix… ».")
            return
        for voice_id in (main["id"], resolver.male_id, resolver.female_id):
            voice = self.catalog.get(voice_id)
            if voice and self.catalog.needs_install(voice):
                self._set_state(IDLE)
                self.engine_needed.emit(voice["engine"])
                return
        engine = get_engine(main["engine"])
        if engine and not engine.available():
            self._set_state(IDLE)
            self.error.emit(engine.unavailable_reason())
            return
        if self.live and self._live_segments is None:
            self._prepare_live(resolver)
            return
        self._start_worker(resolver)

    def stop(self) -> None:
        """Stop reading and keep the current position."""
        self._restart_timer.stop()
        if self._preparer:
            self._preparer.cancel()
            self._keep_alive(self._preparer)
            self._preparer = None
        self._stop_worker()
        if self.state != IDLE:
            self._set_state(IDLE)
            self.status.emit("")

    def restart(self) -> None:
        """Go back to the beginning and read."""
        self.stop()
        self.play(0)

    def seek(self, base_index: int) -> None:
        """Move to a segment; keeps reading if it was reading."""
        if not self.base:
            return
        self.index = min(max(0, base_index), len(self.base) - 1)
        seg = self.base[self.index]
        self.segment_changed.emit(seg.start, seg.end, self.index)
        self.position_changed.emit(self.index, len(self.base))
        if self.state in (PLAYING, PAUSED):
            self.stop()
            self.play(self.index)

    def play_from_position(self, char_pos: int) -> None:
        """Click in the text: read from the clicked sentence."""
        index = segment_at(self.base, char_pos)
        if index >= 0:
            self.stop()
            self.play(index)

    def toggle_live(self) -> None:
        """Switch between simple reading and live AI reading."""
        was_reading = self.state in (PLAYING, PAUSED, PREPARING)
        self.stop()
        self.live = not self.live
        self._live_segments = None
        self.live_changed.emit(self.live)
        if self.live or was_reading:
            self.play(self.index)

    # ── Internals ────────────────────────────────────────────────────────────
    def _set_state(self, state: str) -> None:
        self.state = state
        self.state_changed.emit(state)

    def _playback_segments(self, resolver: VoiceResolver) -> list[Segment]:
        if self.live and self._live_segments is not None:
            return self._live_segments
        out: list[Segment] = []
        for seg in self.base:
            voice = resolver.voice_for(seg) or {}
            engine = get_engine(voice.get("engine", ""))
            limit = engine.max_chars if engine else CLONED_VOICE_SEGMENT_CHARS
            if self.catalog.is_slow(voice.get("id", "")):
                limit = min(limit, CLONED_VOICE_SEGMENT_CHARS)
            if len(seg.text) > limit:
                out.extend(split_segments([seg], limit))
            else:
                out.append(seg)
        return out

    def _start_worker(self, resolver: VoiceResolver) -> None:
        self._stop_preloader()
        self._stop_worker()
        self.playback = self._playback_segments(resolver)
        starts = [s.start for s in self.playback]
        start = min(bisect.bisect_left(starts, self.base[self.index].start), len(self.playback) - 1)
        self._generation += 1
        gen = self._generation
        worker = ReadingWorker(self.playback, max(0, start), resolver, self.params())
        worker.segment_started.connect(lambda i, g=gen: self._on_segment(i, g))
        worker.reading_done.connect(lambda g=gen: self._on_done(g))
        worker.failed.connect(lambda msg, g=gen: self._on_failed(msg, g))
        worker.status.connect(lambda msg, g=gen: g == self._generation and self.status.emit(msg))
        worker.recording.connect(lambda n, t, eta, g=gen: g == self._generation and self.recording.emit(n, t, eta))
        self._worker = worker
        worker.start()
        self._set_state(PLAYING)

    def _stop_worker(self) -> None:
        if self._worker:
            self._generation += 1
            worker = self._worker
            self._worker = None
            worker.stop()
            self._keep_alive(worker)

    def _keep_alive(self, thread) -> None:
        """A slow engine may still be generating: keep the thread referenced until it ends."""
        if thread.isRunning():
            self._zombies.append(thread)
            thread.finished.connect(lambda t=thread: t in self._zombies and self._zombies.remove(t))

    def _restart_now(self) -> None:
        if self.state == PLAYING:
            self._stop_worker()
            self.play(self.index)

    def _on_segment(self, playback_index: int, gen: int) -> None:
        if gen != self._generation or playback_index >= len(self.playback):
            return
        seg = self.playback[playback_index]
        self.index = max(0, segment_at(self.base, seg.start))
        self.segment_changed.emit(seg.start, seg.end, self.index)
        self.position_changed.emit(self.index, len(self.base))

    def _on_done(self, gen: int) -> None:
        if gen != self._generation:
            return
        self._worker = None
        self._set_state(IDLE)
        self.index = 0
        self.position_changed.emit(len(self.base), len(self.base))
        self.status.emit("Lecture terminée.")
        self.book_finished.emit()

    def _on_failed(self, message: str, gen: int) -> None:
        if gen != self._generation:
            return
        self._stop_worker()
        self._set_state(IDLE)
        self.error.emit(message)

    def _prepare_live(self, resolver: VoiceResolver) -> None:
        book = self.book
        if not book:
            return
        meta = self.config.book_meta(book.path)
        preparer = LiveReadingPreparer(self.base, set(book.analysis.characters), self.catalog,
                                       resolver.main_voice_id, resolver.male_id, resolver.female_id,
                                       meta.get("character_voices", {}), self.config.get("ui_language", "fr"),
                                       meta.get("character_designs", {}), book.path,
                                       narrator_id=meta.get("narrator_voice", ""),
                                       character_genders=meta.get("character_genders", {}),
                                       character_merges=meta.get("character_merges", {}),
                                       character_ignored=set(meta.get("character_ignored", [])))
        preparer.status.connect(self.status.emit)
        preparer.ready.connect(lambda segs, stats, p=preparer: self._on_live_ready(segs, stats, p))
        preparer.failed.connect(lambda msg, p=preparer: self._on_live_failed(msg, p))
        self._preparer = preparer
        self._set_state(PREPARING)
        preparer.start()

    def _on_live_ready(self, segments: list[Segment], stats: dict, preparer: LiveReadingPreparer) -> None:
        if preparer is not self._preparer:
            return
        self._preparer = None
        self._live_segments = segments
        log.info("Lecture vivante prête : %s", stats)
        self.status.emit("Lecture vivante IA prête.")
        self._start_worker(self.resolver())

    def _on_live_failed(self, message: str, preparer: LiveReadingPreparer) -> None:
        if preparer is not self._preparer:
            return
        self._preparer = None
        self._set_state(IDLE)
        self.error.emit(message)

    def shutdown(self) -> None:
        """Stop everything before the window closes."""
        self._stop_preloader()
        self.stop()
        for thread in list(self._zombies):
            thread.wait(3000)
