"""Export a book to WAV or MP3 (whole book or one file per chapter),
optionally with SRT subtitles. Runs in a QThread; can be cancelled.

Every engine (Edge, Piper, cloned voice, ElevenLabs) goes
through the common interface, so the v2 bugs are gone: Google voices no
longer fall into the ElevenLabs path, and Edge emotions never touch the
undefined ``style_degree`` of the SETUP version.
"""
from __future__ import annotations

import logging
import threading
import wave
from uuid import uuid4
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Signal

from laplume.core.analysis import Chapter
from laplume.core.segmentation import CLONED_VOICE_SEGMENT_CHARS, Segment, split_segments
from laplume.tts.audio_cache import CACHE, segment_key
from laplume.tts.base import EngineError, apply_gain, apply_speed, get_engine, recording_request
from laplume.tts.resolver import ReadingParams, VoiceResolver
from laplume.tts.voice_fx import postprocess_audio

log = logging.getLogger(__name__)


@dataclass
class ExportJob:
    """One output file and the segments it contains."""

    path: Path
    segments: list[Segment]


def srt_timestamp(seconds: float) -> str:
    """Format seconds as an SRT timestamp (HH:MM:SS,mmm)."""
    ms = int(round(seconds * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_jobs(out_path: Path, segments: list[Segment], chapters: list[Chapter],
               per_chapter: bool) -> list[ExportJob]:
    """One job for the whole book, or one per chapter (« Livre - 01 Chapitre 1.wav »)."""
    if not per_chapter or not chapters:
        return [ExportJob(out_path, segments)]
    bounds = [c.offset for c in chapters] + [10 ** 12]
    jobs: list[ExportJob] = []
    before = [s for s in segments if s.start < bounds[0]]
    for index, chapter in enumerate(chapters):
        part = [s for s in segments if bounds[index] <= s.start < bounds[index + 1]]
        if index == 0:
            part = before + part
        if not part:
            continue
        safe = "".join(ch for ch in chapter.title[:40] if ch.isalnum() or ch in " -_").strip()
        name = f"{out_path.stem} - {index + 1:02d} {safe}{out_path.suffix}"
        jobs.append(ExportJob(out_path.with_name(name), part))
    return jobs or [ExportJob(out_path, segments)]


class AudioExportWorker(QThread):
    """Synthesise every segment and write the audio files."""

    progress = Signal(int, int)     # current, total
    status = Signal(str)
    done = Signal(str)              # first written file
    failed = Signal(str)

    def __init__(self, jobs: list[ExportJob], resolver: VoiceResolver, params: ReadingParams,
                 output_format: str = "wav", with_srt: bool = False) -> None:
        super().__init__()
        self.jobs = jobs
        self.resolver = resolver
        self.params = params
        self.output_format = output_format.lower()
        self.with_srt = with_srt
        self._stop = threading.Event()

    def cancel(self) -> None:
        """Stop after the current segment; partial files are removed."""
        self._stop.set()

    def _prepare(self, segments: list[Segment]) -> list[Segment]:
        catalog = self.resolver.catalog
        return split_segments(segments, CLONED_VOICE_SEGMENT_CHARS,
                              lambda s: catalog.is_slow((self.resolver.voice_for(s) or {}).get("id", "")))

    def run(self) -> None:
        jobs = [ExportJob(j.path, self._prepare(j.segments)) for j in self.jobs]
        total = sum(len(j.segments) for j in jobs) or 1
        current = 0
        written: list[Path] = []
        wav_path: Path | None = None
        try:
            for job in jobs:
                wav_path = job.path.with_name(f".{uuid4().hex}.wav")
                srt: list[str] = []
                clock = 0.0
                writer = None
                try:
                    for seg in job.segments:
                        if self._stop.is_set():
                            raise InterruptedError
                        current += 1
                        self.progress.emit(current, total)
                        audio, sr = self._synth(seg)
                        if writer is None:
                            writer = wave.open(str(wav_path), "wb")
                            writer.setnchannels(1)
                            writer.setsampwidth(2)
                            writer.setframerate(sr)
                        elif sr != writer.getframerate():
                            audio = _resample(audio, sr, writer.getframerate())
                            sr = writer.getframerate()
                        writer.writeframes((audio * 32767).astype(np.int16).tobytes())
                        duration = len(audio) / sr
                        if self.with_srt and seg.text.strip():
                            srt.append(f"{len(srt) + 1}\n{srt_timestamp(clock)} --> "
                                       f"{srt_timestamp(clock + duration)}\n{seg.text.strip()}\n")
                        clock += duration
                        pause = self.resolver.cinematic_pause(seg, self.params)
                        if pause > 0:
                            writer.writeframes(np.zeros(int(sr * pause), dtype=np.int16).tobytes())
                            clock += pause
                finally:
                    if writer is not None:
                        writer.close()
                final = self._finalize(wav_path, job.path)
                written.append(final)
                if srt:
                    final.with_suffix(".srt").write_text("\n".join(srt), encoding="utf-8")
        except InterruptedError:
            if wav_path:
                wav_path.unlink(missing_ok=True)
            self.status.emit("Export annulé.")
            return
        except EngineError as exc:
            if wav_path:
                wav_path.unlink(missing_ok=True)
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            log.exception("Export audio impossible")
            self.failed.emit(f"Export impossible : {exc}")
            return
        self.done.emit(str(written[0]) if written else "")

    def _synth(self, seg: Segment) -> tuple[np.ndarray, int]:
        voice = self.resolver.voice_for(seg)
        engine = get_engine(voice.get("engine", "")) if voice else None
        if not voice or not engine:
            raise EngineError("Aucune voix disponible pour l'export.")
        request = self.resolver.request_for(seg, self.params)
        request.stop = self._stop
        # The effects level the loudness again: the volume has to come after them.
        volume, recording = request.volume, recording_request(engine, request)
        audio, sr = CACHE.get(segment_key(voice, recording)) or engine.synthesize(voice, recording)
        if len(audio) > 0:
            audio = apply_speed(engine, audio, sr, request)
            audio, sr = postprocess_audio(audio, sr, request.voice_fx, request.humanize, request.text,
                                          request.harmonize)
        return apply_gain(audio, volume), sr

    def _finalize(self, wav_path: Path, target: Path) -> Path:
        """Stream to MP3 without loading a whole book into RAM or requiring ffmpeg."""
        if self.output_format == "mp3":
            import soundfile as sf
            temp = wav_path.with_suffix(".mp3")
            try:
                with sf.SoundFile(wav_path) as source, sf.SoundFile(
                    temp, "w", samplerate=source.samplerate, channels=source.channels,
                    format="MP3", subtype="MPEG_LAYER_III",
                ) as output:
                    for block in source.blocks(blocksize=65536, dtype="float32"):
                        if self._stop.is_set():
                            raise InterruptedError
                        output.write(block)
                result = target.with_suffix(".mp3")
                temp.replace(result)
                wav_path.unlink(missing_ok=True)
                return result
            except InterruptedError:
                raise
            except Exception as exc:
                self.status.emit(f"Conversion MP3 impossible. Le WAV est conservé. {exc}")
            finally:
                temp.unlink(missing_ok=True)
        result = target.with_suffix(".wav")
        if result.exists() and self.output_format == "mp3":
            result = wav_path.with_name(f"{target.stem}-{uuid4().hex[:8]}.wav")
        wav_path.replace(result)
        return result


def _resample(audio: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    """Linear resampling, used when voices with different rates are mixed."""
    if sr_from == sr_to or len(audio) == 0:
        return audio
    new_len = int(len(audio) * sr_to / sr_from)
    return np.interp(np.linspace(0, len(audio) - 1, new_len), np.arange(len(audio)), audio).astype(np.float32)
