"""Two-tier (RAM + disk) audio cache and background pre-generator for instant playback.

Segments are stored as compact 16-bit PCM at unity volume, both in memory and
on disk (%LOCALAPPDATA%/LaPlumeLumineuse/audio_cache), so pre-generated books
play instantaneously even after restarting the application.
"""
from __future__ import annotations

import hashlib
import logging
import os
import struct
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Signal

from laplume.core.segmentation import Segment
from laplume.storage import paths

from .base import EngineError, SynthRequest, get_engine, recording_request
from .resolver import ReadingParams, VoiceResolver

log = logging.getLogger(__name__)

MAX_RAM_BYTES = 120_000_000      # ~120 MB in RAM
MAX_DISK_BYTES = 500_000_000     # ~500 MB on disk (~3 hours of 24 kHz audio)
PREGENERATE_COUNT = 30           # segments pre-generated ahead when idle
_HEADER = struct.Struct("<4sI")  # magic 'LPL1' + sample_rate


def cache_key(voice_id: str, text: str, speed: float, pitch: str, emotion: str, fx_tag: str = "") -> tuple:
    """Stable lookup key for one synthesized segment (independent of volume)."""
    if fx_tag:
        return (voice_id, text, round(speed, 2), pitch or "+0Hz", emotion or "", fx_tag)
    return (voice_id, text, round(speed, 2), pitch or "+0Hz", emotion or "")


def segment_key(voice: dict, request: SynthRequest) -> tuple:
    """Key of the *raw* voice recording of a passage.

    Effects, humanization and volume are applied at playback, so changing them
    never records the passage again. Re-recording a cloned voice under the same
    name changes the key through the date of its reference file.
    """
    stamp = ""
    reference = voice.get("speaker_wav")
    if reference:
        try:
            stamp = f"ref:{os.stat(paths.from_portable(reference)).st_mtime_ns}"
        except OSError:
            pass
    return cache_key(voice.get("base_voice_id") or voice["id"], request.text, request.speed,
                     request.pitch, request.emotion, stamp)


def _disk_name(key: tuple) -> str:
    # "raw3": older files could hold the fallback voice under the name of the chosen one.
    raw = ("raw3|" + "|".join(str(part) for part in key)).encode("utf-8")
    return hashlib.sha1(raw).hexdigest() + ".lpl"


class AudioCache:
    """Thread-safe LRU cache (RAM + optional persistent disk backing)."""

    def __init__(self, max_bytes: int = MAX_RAM_BYTES, disk_dir: Path | None = None,
                 max_disk_bytes: int = MAX_DISK_BYTES) -> None:
        self._max_bytes = max_bytes
        self._disk_dir = disk_dir
        self._max_disk_bytes = max_disk_bytes
        self._items: OrderedDict[tuple, tuple[bytes, int]] = OrderedDict()
        self._bytes = 0
        self._disk_writes = 0
        self._lock = threading.Lock()
        self._inflight: dict[tuple, threading.Event] = {}

    def _disk_path(self, key: tuple) -> Path | None:
        return (self._disk_dir / _disk_name(key)) if self._disk_dir else None

    def get(self, key: tuple) -> tuple[np.ndarray, int] | None:
        """Return (mono float32 audio in -1..1, sample_rate) or None."""
        with self._lock:
            entry = self._items.get(key)
            if entry is not None:
                self._items.move_to_end(key)
                pcm, sr = entry
                return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32767.0, sr
        disk = self._disk_path(key)
        if disk and disk.exists():
            try:
                blob = disk.read_bytes()
                if len(blob) > _HEADER.size:
                    magic, sr = _HEADER.unpack_from(blob, 0)
                    if magic == b"LPL2" and sr > 0:
                        pcm = blob[_HEADER.size:]
                        self._put_ram(key, pcm, sr)
                        return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32767.0, sr
            except OSError:
                pass
        return None

    def _put_ram(self, key: tuple, pcm: bytes, sr: int) -> None:
        size = len(pcm)
        if size > self._max_bytes:
            return
        with self._lock:
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= len(old[0])
            while self._bytes + size > self._max_bytes and self._items:
                _, evicted = self._items.popitem(last=False)
                self._bytes -= len(evicted[0])
            self._items[key] = (pcm, sr)
            self._bytes += size

    def put(self, key: tuple, audio: np.ndarray, sr: int) -> None:
        """Store *audio* (mono float32 in -1..1) in RAM and on disk."""
        if audio is None or len(audio) == 0 or sr <= 0:
            return
        pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        self._put_ram(key, pcm, sr)
        disk = self._disk_path(key)
        if disk:
            try:
                disk.parent.mkdir(parents=True, exist_ok=True)
                tmp = disk.with_suffix(".tmp")
                tmp.write_bytes(_HEADER.pack(b"LPL2", int(sr)) + pcm)
                os.replace(tmp, disk)
                self._disk_writes += 1
                if self._disk_writes % 20 == 0:
                    self._prune_disk()
            except OSError:
                pass

    def _prune_disk(self) -> None:
        if not self._disk_dir or not self._disk_dir.exists():
            return
        try:
            files = [(p.stat().st_mtime, p.stat().st_size, p) for p in self._disk_dir.glob("*.lpl")]
        except OSError:
            return
        total = sum(size for _, size, _ in files)
        if total <= self._max_disk_bytes:
            return
        for _, size, path in sorted(files):
            try:
                path.unlink(missing_ok=True)
                total -= size
            except OSError:
                pass
            if total <= int(self._max_disk_bytes * 0.85):
                break

    def has(self, key: tuple) -> bool:
        with self._lock:
            if key in self._items:
                return True
        disk = self._disk_path(key)
        return bool(disk and disk.exists())

    def begin_inflight(self, key: tuple) -> threading.Event | None:
        """Mark *key* as currently synthesizing. Returns existing Event if already in-flight."""
        with self._lock:
            existing = self._inflight.get(key)
            if existing is not None:
                return existing
            self._inflight[key] = threading.Event()
            return None

    def end_inflight(self, key: tuple) -> None:
        """Signal any waiter that synthesis for *key* finished."""
        with self._lock:
            event = self._inflight.pop(key, None)
        if event is not None:
            event.set()

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0


CACHE = AudioCache(disk_dir=paths.ENGINES_DIR.parent / "audio_cache")


class BookPreloader(QThread):
    """Pre-generates upcoming segments in the background before the user hits Play."""

    progress = Signal(int, int)      # ready_count, target_count
    finished_batch = Signal(int)     # total ready

    def __init__(self, segments: list[Segment], start_index: int, resolver: VoiceResolver,
                 params: ReadingParams, limit: int = PREGENERATE_COUNT) -> None:
        super().__init__()
        self.segments = segments
        self.start_index = max(0, start_index)
        self.resolver = resolver
        self.params = params
        self.limit = limit
        self._stop = threading.Event()
        self._discard = threading.Event()

    def discard(self) -> None:
        """Stop, and abandon the recording in progress: another voice was chosen."""
        self._discard.set()
        self._stop.set()

    def stop(self) -> None:
        """Ask the preloader to stop after the current segment."""
        self._stop.set()

    def run(self) -> None:
        end = min(len(self.segments), self.start_index + self.limit)
        total = max(0, end - self.start_index)
        if total == 0:
            return
        self._record_together(end)
        ready = 0
        for idx in range(self.start_index, end):
            if self._stop.is_set():
                return
            seg = self.segments[idx]
            voice = self.resolver.voice_for(seg)
            engine = get_engine(voice.get("engine", "")) if voice else None
            if not voice or not engine or not engine.available():
                return
            req = recording_request(engine, self.resolver.request_for(seg, self.params))
            key = segment_key(voice, req)
            if CACHE.has(key):
                ready += 1
                self.progress.emit(ready, total)
                continue
            if CACHE.begin_inflight(key) is not None:
                continue
            req.stop = self._stop
            try:
                audio, sr = engine.synthesize(voice, req)
                if len(audio) > 0:          # always save completed audio, even if Play just started
                    CACHE.put(key, audio, sr)
                    ready += 1
                    if not self._stop.is_set():
                        self.progress.emit(ready, total)
            except EngineError as exc:
                log.debug("Pré-génération interrompue (segment %d) : %s", idx, exc)
                return
            except Exception:
                log.debug("Pré-génération ignorée (segment %d)", idx, exc_info=True)
                return
            finally:
                CACHE.end_inflight(key)
        if not self._stop.is_set():
            self.finished_batch.emit(ready)

    def _record_together(self, end: int) -> None:
        """Passages of an engine that records several at once: as fast as a single one."""
        jobs, engine = [], None
        for seg in self.segments[self.start_index:end]:
            voice = self.resolver.voice_for(seg)
            candidate = get_engine(voice.get("engine", "")) if voice else None
            if (not candidate or getattr(candidate, "batch_size", 1) < 2 or not candidate.available()
                    or (engine and candidate is not engine) or not any(c.isalnum() for c in seg.text)):
                continue
            request = recording_request(candidate, self.resolver.request_for(seg, self.params))
            request.cancel = self._discard
            key = segment_key(voice, request)
            if CACHE.has(key) or CACHE.begin_inflight(key) is not None:
                continue
            engine = candidate
            jobs.append((voice, request, key))
        if not jobs:
            return
        try:
            if not self._stop.is_set():
                clips = engine.synthesize_batch([(voice, request) for voice, request, _key in jobs])
                for (_voice, _request, key), (audio, sr) in zip(jobs, clips):
                    CACHE.put(key, audio, sr)
        except EngineError as exc:
            log.debug("Pré-génération groupée impossible : %s", exc)
        finally:
            for _voice, _request, key in jobs:
                CACHE.end_inflight(key)
