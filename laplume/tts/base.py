"""Common interface shared by every speech engine.

Reading, voice test and audio export all go through :class:`Engine`, so a
new engine only has to implement :meth:`Engine.synthesize`.

A *voice* is a plain dict (kept JSON-compatible with v2):
    {"id", "name", "engine", "language", "gender", "path", "config_path",
     "voice_id", "speaker_wav", "is_custom"}
"""
from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

Audio = tuple[np.ndarray, int]


@dataclass
class SynthRequest:
    """What to say and how."""

    text: str
    speed: float = 1.0           # 1.0 = normal
    volume: float = 0.95         # 0..2
    pitch: str = "+0Hz"          # Edge-style pitch offset
    emotion: str = ""
    language: str = "fr"
    voice_fx: dict | None = None
    humanize: str = "off"
    harmonize: bool = False      # bring every voice to the same loudness
    stop: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event | None = None      # set when the recording itself is no longer useful
    used_fallback: bool = False  # set when another voice had to read this passage


class EngineError(RuntimeError):
    """Readable error raised by an engine (shown to the user as is)."""


class Engine(ABC):
    """Base class of every speech engine."""

    name: str = ""
    label: str = ""
    online: bool = False         # needs internet
    slow: bool = False           # never chosen automatically (cloned voice)
    heavy: bool = False          # GPU/CPU-heavy neural model: keep prefetch & preload light
    paid: bool = False
    max_chars: int = 550
    speed_range: tuple[float, float] = (0.25, 4.0)
    speed_after: bool = False    # records at normal speed; the speed is applied at playback
    batch_size: int = 1          # passages recorded in one go by synthesize_batch()
    loading_seconds: float = 0.0  # total time spent loading models
    module: str = ""             # python module that must be importable

    def available(self) -> bool:
        """True when the engine's library is installed."""
        return not self.module or importlib.util.find_spec(self.module) is not None

    def unavailable_reason(self) -> str:
        """Message shown when :meth:`available` is False."""
        return f"Le moteur {self.label} n'est pas installé."

    def system_voices(self) -> list[dict]:
        """Voices provided by the engine itself (custom voices come from config)."""
        return []

    def clamp_speed(self, speed: float) -> float:
        """Keep the speed inside what the engine supports."""
        low, high = self.speed_range
        try:
            value = float(speed)
        except (TypeError, ValueError):
            value = 1.0
        return max(low, min(high, value))

    @abstractmethod
    def synthesize(self, voice: dict, request: SynthRequest) -> Audio:
        """Return (mono float32 audio in -1..1, sample rate)."""

    def warm_up(self, voice: dict) -> None:
        """Optional: prepare a voice in advance (load model, cache speaker)."""


# ── Registry ─────────────────────────────────────────────────────────────────
_ENGINES: dict[str, Engine] = {}


def register(engine: Engine) -> Engine:
    """Add an engine instance to the registry."""
    _ENGINES[engine.name] = engine
    return engine


def get_engine(name: str) -> Engine | None:
    """Engine by name."""
    _load_builtin_engines()
    return _ENGINES.get(name)


ENGINE_ORDER = ("edge", "piper", "pocket", "kyutai")


def all_engines() -> list[Engine]:
    """Every registered engine, in display order."""
    _load_builtin_engines()
    rank = {name: i for i, name in enumerate(ENGINE_ORDER)}
    return sorted(_ENGINES.values(), key=lambda e: rank.get(e.name, 99))


_BUILTINS_LOADED = False


def _load_builtin_engines() -> None:
    global _BUILTINS_LOADED
    if _BUILTINS_LOADED:
        return
    _BUILTINS_LOADED = True
    import importlib
    for module in ("piper", "edge", "natural"):
        importlib.import_module(f"{__package__}.{module}")   # each module registers itself


# ── Audio helpers ────────────────────────────────────────────────────────────
def smooth_audio(audio: np.ndarray, sr: int, fade_ms: int = 8) -> np.ndarray:
    """Apply gentle fade-in/out and soft RMS loudness levelling for natural flow."""
    if len(audio) == 0 or sr <= 0:
        return audio
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio = audio.copy()
    rms = float(np.sqrt(np.mean(audio * audio)))
    if rms > 0.008:
        gain = max(0.35, min(2.2, 0.14 / rms))
        peak = float(np.max(np.abs(audio)))
        if peak * gain > 0.92:
            gain = 0.92 / peak
        audio *= gain
    fade = min(int(sr * fade_ms / 1000), len(audio) // 4)
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        audio[:fade] *= ramp
        audio[-fade:] *= ramp[::-1]
    return audio


def time_stretch(audio: np.ndarray, sr: int, speed: float) -> np.ndarray:
    """Pitch-preserving WSOLA time-stretch so engines without native speed obey *speed*."""
    if len(audio) == 0 or sr <= 0 or abs(speed - 1.0) < 0.01:
        return audio
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    win = max(256, int(sr * 0.040) & ~1)      # ~40 ms even window
    hop_out = win // 2                        # 50 % Hann overlap (exact COLA)
    if len(audio) < win * 2:
        return audio
    hop_in = max(1, int(round(hop_out * float(speed))))
    delta = win // 4                          # ~10 ms search radius (~1-2 pitch periods)
    hann = np.hanning(win).astype(np.float32)

    n_frames = max(1, int((len(audio) - win) / hop_in) + 1)
    out = np.zeros((n_frames - 1) * hop_out + win, dtype=np.float32)

    # First frame copied directly at offset 0
    out[:win] += audio[:win] * hann
    prev_in = 0

    for k in range(1, n_frames):
        target = k * hop_in
        if target + win > len(audio):
            break
        ref_start = prev_in + hop_out
        if ref_start + win <= len(audio):
            ref = audio[ref_start:ref_start + win]
            lo = max(0, target - delta)
            hi = min(len(audio) - win, target + delta)
            if hi > lo:
                region = audio[lo:hi + win]
                corr = np.correlate(region, ref, mode="valid")
                best = lo + int(np.argmax(corr))
            else:
                best = target
        else:
            best = target
        pos_out = k * hop_out
        out[pos_out:pos_out + win] += audio[best:best + win] * hann
        prev_in = best

    valid_len = min(len(out), int(round(len(audio) / float(speed))))
    return out[:max(win, valid_len)]


def recording_request(engine: Engine, request: SynthRequest) -> SynthRequest:
    """What has to be recorded: a speed applied afterwards must not record the passage again."""
    return replace(request, volume=1.0, speed=1.0 if getattr(engine, "speed_after", False) else request.speed)


def apply_speed(engine: Engine, audio: np.ndarray, sr: int, request: SynthRequest) -> np.ndarray:
    """Speed of a recording made at normal speed."""
    if not getattr(engine, "speed_after", False):
        return audio
    return time_stretch(audio, sr, engine.clamp_speed(request.speed))


def finish_audio(audio: np.ndarray, volume: float) -> np.ndarray:
    """Mono float32, volume applied once, clipped to -1..1."""
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return np.clip(audio * float(volume), -1.0, 1.0).astype(np.float32)


def apply_gain(audio: np.ndarray, gain: float) -> np.ndarray:
    """Final volume. Boosts are rounded off near full scale instead of crackling."""
    out = np.asarray(audio, dtype=np.float32) * float(gain)
    if gain > 1.0:
        knee = 0.8
        level = np.abs(out)
        loud = level > knee
        out[loud] = np.sign(out[loud]) * (knee + (1 - knee) * np.tanh((level[loud] - knee) / (1 - knee)))
    return np.clip(out, -1.0, 1.0).astype(np.float32)


def trim_silence(audio: np.ndarray, sr: int, threshold: float = 0.005, keep_ms: int = 30) -> np.ndarray:
    """Cut leading/trailing silence added by engines while keeping a brief natural tail."""
    if len(audio) == 0:
        return audio
    mask = np.abs(audio) > threshold
    if not np.any(mask):
        return audio
    keep = max(1, int(sr * keep_ms / 1000))
    first = max(0, int(np.argmax(mask)) - keep)
    last = min(len(audio), len(audio) - int(np.argmax(mask[::-1])) + keep)
    return audio[first:last]


def add_pause(audio: np.ndarray, sr: int, seconds: float) -> np.ndarray:
    """Append *seconds* of silence."""
    if seconds <= 0:
        return audio
    return np.concatenate([audio, np.zeros(int(sr * seconds), dtype=np.float32)])


def decode_audio_file(path: str) -> Audio:
    """Read an MP3/WAV file produced by an online engine."""
    import soundfile as sf
    audio, sr = sf.read(path, dtype="float32", always_2d=False)
    return audio, int(sr)


def temp_audio_path(suffix: str = ".mp3") -> str:
    """Create an empty temporary file and return its path (caller deletes it)."""
    fd, path = tempfile.mkstemp(suffix=suffix, prefix="laplume_")
    os.close(fd)
    return path


def remove_quietly(path: str) -> None:
    """Delete a temporary file, ignoring errors."""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass
