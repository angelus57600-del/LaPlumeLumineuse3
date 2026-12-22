"""Voice Studio DSP engine: Parselmouth (pitch/formants/expressivity) + Pedalboard (EQ/reverb/echo/filters).

Applies natural, studio-grade voice transformations to any TTS engine
(Piper, Pocket TTS, Kyutai TTS, Edge TTS, or cloned voices) in memory.
"""
from __future__ import annotations

import hashlib
import logging
import math
from dataclasses import dataclass

import numpy as np

from .base import apply_gain, smooth_audio, time_stretch

log = logging.getLogger(__name__)

# ── Parameter bounds ─────────────────────────────────────────────────────────
PITCH_RANGE = (-12.0, 12.0)       # semitones (0.1 step)
FORMANT_RANGE = (0.75, 1.35)      # formant shift ratio (0.01 step)
SPEED_RANGE = (0.60, 1.60)        # speed multiplier (0.01 step)
EXPRESSIVITY_RANGE = (0.50, 1.50) # pitch range factor (0.05 step)
EQ_RANGE = (-10.0, 10.0)          # dB for bass / treble shelf (0.5 dB step)
PCT_RANGE = (0, 100)              # percent (breathiness, grit, reverb, echo, double_voice)
VOLUME_RANGE = (10, 200)          # percent
PAUSE_RANGE = (0.50, 2.00)        # pause multiplier

ECHO_MODES = ("court", "long")
SPECIAL_FILTERS = (
    "Aucun",
    "Téléphone",
    "Radio / Talkie-walkie",
    "Robot / Cyber",
    "Sous l'eau / Casque",
)

# ── 1-click Studio presets ───────────────────────────────────────────────────
STUDIO_PRESETS: list[tuple[str, dict]] = [
    ("Normal", {}),
    ("Enfant", {"pitch_semitones": 4.0, "formant_ratio": 1.22, "speed": 1.05}),
    ("Adolescent", {"pitch_semitones": 2.0, "formant_ratio": 1.10, "speed": 1.03}),
    ("Femme douce", {"pitch_semitones": 1.5, "formant_ratio": 1.08, "breathiness": 25, "bass_db": 2.0}),
    ("Homme grave", {"pitch_semitones": -3.0, "formant_ratio": 0.88, "bass_db": 4.0, "speed": 0.95}),
    ("Vieillard", {"pitch_semitones": -2.0, "formant_ratio": 0.92, "grit": 45, "speed": 0.85}),
    ("Chuchotement", {"breathiness": 70, "bass_db": -4.0, "treble_db": 4.0, "speed": 0.90}),
    ("Monstre / Démon", {"pitch_semitones": -6.0, "formant_ratio": 0.78, "grit": 40, "double_voice": 50, "reverb": 35}),
    ("Robot / IA", {"pitch_range": 0.5, "special_filter": "Robot / Cyber"}),
    ("Voix intérieure / Télépathie", {"reverb": 60, "echo": 30, "breathiness": 20}),
]
STUDIO_PRESET_MAP: dict[str, dict] = {name: params for name, params in STUDIO_PRESETS}
# Compact compatibility list [(name, pitch, formant, speed)] for existing widgets
VOICE_PRESETS: list[tuple[str, float, float, float]] = [
    (name, float(p.get("pitch_semitones", 0.0)), float(p.get("formant_ratio", 1.0)), float(p.get("speed", 1.0)))
    for name, p in STUDIO_PRESETS
]
CUSTOM_PRESET_LABEL = "Personnalisé"

HUMANIZE_LEVELS: list[tuple[str, str]] = [
    ("Désactivé", "off"),
    ("Subtil", "subtil"),
    ("Naturel", "naturel"),
    ("Expressif", "expressif"),
]
_HUMANIZE_STRENGTH: dict[str, float] = {
    "off": 0.0,
    "subtil": 0.55,
    "naturel": 1.0,
    "expressif": 1.4,
}
LONG_SENTENCE_BREATH_CHARS = 85


def _clamp(value: float, bounds: tuple[float, float], default: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return max(bounds[0], min(bounds[1], v))


@dataclass
class VoiceTransform:
    """Full Studio Vocal parameter set (Identity + Texture + Space/FX)."""

    # A. Identité
    pitch_semitones: float = 0.0
    formant_ratio: float = 1.0
    speed: float = 1.0
    pitch_range: float = 1.0
    # B. Texture & Couleur sonore
    bass_db: float = 0.0
    treble_db: float = 0.0
    breathiness: int = 0
    grit: int = 0
    # C. Espace & Effets spéciaux
    reverb: int = 0
    echo: int = 0
    echo_time: str = "court"
    double_voice: int = 0
    special_filter: str = "Aucun"
    # D. Équilibrage
    volume_pct: int = 100
    pause_scale: float = 1.0

    def __post_init__(self) -> None:
        self.pitch_semitones = round(_clamp(self.pitch_semitones, PITCH_RANGE, 0.0), 2)
        self.formant_ratio = round(_clamp(self.formant_ratio, FORMANT_RANGE, 1.0), 2)
        self.speed = round(_clamp(self.speed, SPEED_RANGE, 1.0), 2)
        self.pitch_range = round(_clamp(self.pitch_range, EXPRESSIVITY_RANGE, 1.0), 2)
        self.bass_db = round(_clamp(self.bass_db, EQ_RANGE, 0.0), 1)
        self.treble_db = round(_clamp(self.treble_db, EQ_RANGE, 0.0), 1)
        self.breathiness = int(round(_clamp(self.breathiness, PCT_RANGE, 0)))
        self.grit = int(round(_clamp(self.grit, PCT_RANGE, 0)))
        self.reverb = int(round(_clamp(self.reverb, PCT_RANGE, 0)))
        self.echo = int(round(_clamp(self.echo, PCT_RANGE, 0)))
        self.echo_time = self.echo_time if self.echo_time in ECHO_MODES else "court"
        self.double_voice = int(round(_clamp(self.double_voice, PCT_RANGE, 0)))
        self.special_filter = self.special_filter if self.special_filter in SPECIAL_FILTERS else "Aucun"
        self.volume_pct = int(round(_clamp(self.volume_pct, VOLUME_RANGE, 100)))
        self.pause_scale = round(_clamp(self.pause_scale, PAUSE_RANGE, 1.0), 2)

    @classmethod
    def from_dict(cls, data: dict | "VoiceTransform" | None) -> "VoiceTransform":
        if isinstance(data, cls):
            return cls(**data.to_dict())
        if not isinstance(data, dict):
            return cls()
        return cls(
            pitch_semitones=data.get("pitch_semitones", data.get("pitch", 0.0)),
            formant_ratio=data.get("formant_ratio", data.get("formant", 1.0)),
            speed=data.get("speed", 1.0),
            pitch_range=data.get("pitch_range", 1.0),
            bass_db=data.get("bass_db", 0.0),
            treble_db=data.get("treble_db", 0.0),
            breathiness=data.get("breathiness", 0),
            grit=data.get("grit", 0),
            reverb=data.get("reverb", 0),
            echo=data.get("echo", 0),
            echo_time=data.get("echo_time", "court"),
            double_voice=data.get("double_voice", 0),
            special_filter=data.get("special_filter", "Aucun"),
            volume_pct=data.get("volume_pct", 100),
            pause_scale=data.get("pause_scale", 1.0),
        )

    @classmethod
    def from_preset(cls, name: str) -> "VoiceTransform":
        if name in STUDIO_PRESET_MAP:
            return cls(**STUDIO_PRESET_MAP[name])
        return cls()

    def to_dict(self) -> dict:
        return {
            "pitch_semitones": self.pitch_semitones,
            "formant_ratio": self.formant_ratio,
            "speed": self.speed,
            "pitch_range": self.pitch_range,
            "bass_db": self.bass_db,
            "treble_db": self.treble_db,
            "breathiness": self.breathiness,
            "grit": self.grit,
            "reverb": self.reverb,
            "echo": self.echo,
            "echo_time": self.echo_time,
            "double_voice": self.double_voice,
            "special_filter": self.special_filter,
            "volume_pct": self.volume_pct,
            "pause_scale": self.pause_scale,
        }

    def needs_praat(self) -> bool:
        return (
            abs(self.pitch_semitones) >= 0.05
            or abs(self.formant_ratio - 1.0) >= 0.005
            or abs(self.speed - 1.0) >= 0.005
            or abs(self.pitch_range - 1.0) >= 0.02
        )

    def is_neutral(self) -> bool:
        return (
            not self.needs_praat()
            and abs(self.bass_db) < 0.1
            and abs(self.treble_db) < 0.1
            and self.breathiness == 0
            and self.grit == 0
            and self.reverb == 0
            and self.echo == 0
            and self.double_voice == 0
            and self.special_filter == "Aucun"
            and self.volume_pct == 100
            and abs(self.pause_scale - 1.0) < 0.02
        )

    def preset_name(self) -> str:
        cur = self.to_dict()
        for name, _ in STUDIO_PRESETS:
            ref = VoiceTransform.from_preset(name).to_dict()
            if all(
                (abs(cur[k] - ref[k]) < 0.05 if isinstance(cur[k], float) else cur[k] == ref[k])
                for k in ref
            ):
                return name
        return CUSTOM_PRESET_LABEL

    def cache_tag(self, humanize: str = "off") -> str:
        parts: list[str] = []
        if not self.is_neutral():
            parts.append(
                f"fx:{self.pitch_semitones:+.2f}:{self.formant_ratio:.2f}:{self.speed:.2f}"
                f":{self.pitch_range:.2f}:{self.bass_db:+.1f}:{self.treble_db:+.1f}"
                f":{self.breathiness}:{self.grit}:{self.reverb}:{self.echo}:{self.echo_time}"
                f":{self.double_voice}:{self.special_filter}:{self.volume_pct}"
            )
        lvl = (humanize or "off").lower()
        if lvl in _HUMANIZE_STRENGTH and _HUMANIZE_STRENGTH[lvl] > 0:
            parts.append(f"hum:{lvl}")
        return "|".join(parts)


def combine_fx(base: VoiceTransform | dict | None, override: VoiceTransform | dict | None) -> VoiceTransform:
    """Effects of a voice once a character/narrator setting is applied on top.

    A setting that only touches volume or pauses keeps the effects of the voice
    itself; any other setting replaces them.
    """
    under, over = VoiceTransform.from_dict(base), VoiceTransform.from_dict(override)
    if over.is_neutral():
        return under
    if VoiceTransform.from_dict({**over.to_dict(), "volume_pct": 100, "pause_scale": 1.0}).is_neutral():
        return VoiceTransform.from_dict({
            **under.to_dict(),
            "volume_pct": under.volume_pct * over.volume_pct / 100.0,
            "pause_scale": under.pause_scale * over.pause_scale,
        })
    return over


# ── Parselmouth (Pitch + Formants + Expressivity + Speed) ────────────────────
def _apply_parselmouth(audio: np.ndarray, sr: int, fx: VoiceTransform) -> np.ndarray:
    import parselmouth
    from parselmouth.praat import call

    samples = np.asarray(audio, dtype=np.float64)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    snd = parselmouth.Sound(samples, sampling_frequency=float(sr))
    new_pitch_median = 0.0
    if abs(fx.pitch_semitones) >= 0.05:
        pitch = snd.to_pitch(pitch_floor=75.0, pitch_ceiling=600.0)
        freqs = pitch.selected_array["frequency"]
        voiced = freqs[freqs > 0]
        if len(voiced) > 0:
            median_hz = float(np.median(voiced))
            shifted = median_hz * (2.0 ** (fx.pitch_semitones / 12.0))
            new_pitch_median = max(55.0, min(580.0, shifted))
    duration_factor = 1.0 / fx.speed
    transformed = call(
        snd,
        "Change gender",
        75.0,
        600.0,
        float(fx.formant_ratio),
        float(new_pitch_median),
        float(fx.pitch_range),
        float(duration_factor),
    )
    out = np.asarray(transformed.values[0], dtype=np.float32)
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)


def _apply_fallback(audio: np.ndarray, sr: int, fx: VoiceTransform) -> np.ndarray:
    """Pure-numpy fallback if Parselmouth is unavailable."""
    out = np.asarray(audio, dtype=np.float32)
    if out.ndim > 1:
        out = out.mean(axis=1)
    factor = (2.0 ** (fx.pitch_semitones / 12.0)) * (fx.formant_ratio ** 0.35)
    if abs(factor - 1.0) >= 0.01 and len(out) > 64:
        stretched = time_stretch(out, sr, 1.0 / factor)
        new_len = max(1, int(round(len(stretched) / factor)))
        out = np.interp(
            np.linspace(0, len(stretched) - 1, new_len),
            np.arange(len(stretched)),
            stretched,
        ).astype(np.float32)
    if abs(fx.speed - 1.0) >= 0.01:
        out = time_stretch(out, sr, fx.speed)
    return out


# ── Texture & Special FX helpers ─────────────────────────────────────────────
def _apply_breathiness(audio: np.ndarray, sr: int, pct: int) -> np.ndarray:
    """Add soft airy breathiness following the speech envelope (great for whispers/soft voices)."""
    if pct <= 0 or len(audio) < 128 or sr < 8000:
        return audio
    amt = pct / 100.0
    rng = np.random.default_rng(12345)
    noise = rng.standard_normal(len(audio)).astype(np.float64)
    try:
        from scipy.signal import butter, sosfiltfilt
        nyq = sr * 0.5
        lo, hi = min(1400.0 / nyq, 0.75), min(5500.0 / nyq, 0.94)
        air = sosfiltfilt(butter(2, [lo, hi], btype="bandpass", output="sos"), noise).astype(np.float32)
        # Smooth speech amplitude envelope (~25 ms window)
        win = max(16, int(sr * 0.025))
        env = np.convolve(np.abs(audio), np.ones(win, dtype=np.float32) / win, mode="same")
    except Exception:
        air = noise.astype(np.float32) * 0.2
        env = np.abs(audio)
    air_rms = float(np.sqrt(np.mean(air * air))) + 1e-8
    air = air * (0.35 / air_rms) * env
    # For strong whisper (>50%), gently attenuate voiced fundamental so air dominates naturally
    dry_gain = max(0.35, 1.0 - 0.55 * amt)
    wet_gain = 0.65 * amt
    return (audio * dry_gain + air * wet_gain).astype(np.float32)


def _apply_double_voice(audio: np.ndarray, sr: int, pct: int) -> np.ndarray:
    """Layer a second voice pitch-shifted down by -5 semitones (demon / deity harmony)."""
    if pct <= 0 or len(audio) < 256:
        return audio
    layer_fx = VoiceTransform(pitch_semitones=-5.0, formant_ratio=0.88)
    try:
        layer = _apply_parselmouth(audio, sr, layer_fx)
    except Exception:
        layer = _apply_fallback(audio, sr, layer_fx)
    n = min(len(audio), len(layer))
    if n < 64:
        return audio
    mix = 0.65 * (pct / 100.0)
    out = audio.copy()
    out[:n] = (out[:n] * (1.0 - 0.25 * mix) + layer[:n] * mix).astype(np.float32)
    return out


def _apply_robot_filter(audio: np.ndarray, sr: int) -> np.ndarray:
    """Cyber / Robot effect: clean ring modulation + short metallic comb delay."""
    t = np.arange(len(audio), dtype=np.float32) / float(sr)
    carrier = np.sin(2.0 * np.pi * 85.0 * t)
    ring = audio * (0.45 + 0.55 * carrier)
    d = max(1, int(sr * 0.011))
    comb = ring.copy()
    if d < len(comb):
        comb[d:] += 0.45 * ring[:-d]
    return comb.astype(np.float32)


def _apply_pedalboard_chain(audio: np.ndarray, sr: int, fx: VoiceTransform) -> np.ndarray:
    """Apply EQ, grit, reverb, echo and special filters via Spotify Pedalboard."""
    has_work = (
        abs(fx.bass_db) >= 0.1
        or abs(fx.treble_db) >= 0.1
        or fx.grit > 0
        or fx.reverb > 0
        or fx.echo > 0
        or fx.special_filter != "Aucun"
    )
    if not has_work:
        return audio

    out = audio.astype(np.float32)
    if fx.special_filter == "Robot / Cyber":
        out = _apply_robot_filter(out, sr)

    try:
        from pedalboard import (
            Chorus, Compressor, Delay, Distortion, HighShelfFilter, HighpassFilter,
            LowShelfFilter, LowpassFilter, Pedalboard, Reverb,
        )
    except ImportError:
        return _apply_fallback_eq(out, sr, fx)

    plugins = []
    # Texture EQ (340 Hz low-shelf & 2200 Hz high-shelf for clear audible warmth/brightness on all voices)
    if abs(fx.bass_db) >= 0.1:
        plugins.append(LowShelfFilter(cutoff_frequency_hz=340.0, gain_db=float(fx.bass_db), q=0.707))
    if abs(fx.treble_db) >= 0.1:
        plugins.append(HighShelfFilter(cutoff_frequency_hz=2200.0, gain_db=float(fx.treble_db), q=0.707))

    # Grain / Voix rauque
    if fx.grit > 0:
        drive = 3.0 + (fx.grit / 100.0) * 16.0
        plugins.append(Distortion(drive_db=drive))
        plugins.append(LowpassFilter(cutoff_frequency_hz=5200.0))

    # Special filters
    if fx.special_filter == "Téléphone":
        plugins.extend([
            HighpassFilter(cutoff_frequency_hz=380.0),
            LowpassFilter(cutoff_frequency_hz=3100.0),
            Compressor(threshold_db=-18.0, ratio=4.0),
        ])
    elif fx.special_filter == "Radio / Talkie-walkie":
        plugins.extend([
            HighpassFilter(cutoff_frequency_hz=480.0),
            LowpassFilter(cutoff_frequency_hz=2600.0),
            Distortion(drive_db=10.0),
            Compressor(threshold_db=-20.0, ratio=5.0),
        ])
    elif fx.special_filter == "Sous l'eau / Casque":
        plugins.extend([
            LowpassFilter(cutoff_frequency_hz=680.0),
            Chorus(rate_hz=0.8, depth=0.35, mix=0.35),
            Reverb(room_size=0.45, damping=0.8, wet_level=0.25, dry_level=0.85),
        ])

    # Echo (Delay)
    if fx.echo > 0:
        delay_s = 0.18 if fx.echo_time == "court" else 0.42
        amt = fx.echo / 100.0
        plugins.append(Delay(delay_seconds=delay_s, feedback=min(0.6, 0.22 + 0.35 * amt), mix=min(0.55, 0.5 * amt)))

    # Reverb (Espace)
    if fx.reverb > 0:
        amt = fx.reverb / 100.0
        plugins.append(Reverb(
            room_size=0.25 + 0.65 * amt,
            damping=0.45,
            wet_level=0.65 * amt,
            dry_level=max(0.35, 1.0 - 0.45 * amt),
        ))

    if not plugins:
        return out

    # Add tail padding when reverb or echo is active so decay doesn't cut abruptly
    tail_s = 0.0
    if fx.echo > 0:
        tail_s = max(tail_s, 0.55 if fx.echo_time == "court" else 1.0)
    if fx.reverb > 0:
        tail_s = max(tail_s, 0.35 + 0.65 * (fx.reverb / 100.0))
    if tail_s > 0:
        out = np.concatenate([out, np.zeros(int(sr * tail_s), dtype=np.float32)])

    board = Pedalboard(plugins)
    processed = board(out.reshape(1, -1), float(sr))
    return np.asarray(processed[0], dtype=np.float32)


def _apply_fallback_eq(audio: np.ndarray, sr: int, fx: VoiceTransform) -> np.ndarray:
    """Minimal fallback if Pedalboard is missing."""
    out = audio
    if fx.grit > 0:
        drive = 1.0 + 3.0 * (fx.grit / 100.0)
        out = np.tanh(out * drive).astype(np.float32)
    return out


# ── Transparent Humanization (micro-tempo + soft breaths) ────────────────────
def _synthesize_soft_breath(sr: int, speech_rms: float, seed: int, strength: float) -> np.ndarray:
    """Generate a natural, quiet vocal-tract inhalation breath (never harsh white noise)."""
    rng = np.random.default_rng(seed)
    dur_s = float(rng.uniform(0.17, 0.23))
    n = max(64, int(sr * dur_s))
    white = rng.standard_normal(n).astype(np.float64)
    try:
        from scipy.signal import butter, sosfiltfilt
        nyq = sr * 0.5
        f1_lo, f1_hi = min(450.0 / nyq, 0.7), min(1350.0 / nyq, 0.85)
        f2_lo, f2_hi = min(1900.0 / nyq, 0.8), min(3400.0 / nyq, 0.94)
        body = sosfiltfilt(butter(2, [f1_lo, f1_hi], btype="bandpass", output="sos"), white) if f1_lo < f1_hi else white
        air = sosfiltfilt(butter(2, [f2_lo, f2_hi], btype="bandpass", output="sos"), white) if f2_lo < f2_hi else 0.0
        breath = (0.72 * body + 0.28 * air).astype(np.float32)
    except Exception:
        breath = np.cumsum(white).astype(np.float32)
        breath -= np.mean(breath)

    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    env = np.maximum(0.0, np.sin(np.pi * np.power(t, 0.85))) ** 1.6
    breath *= env

    b_rms = float(np.sqrt(np.mean(breath * breath))) + 1e-8
    target_rms = max(0.0025, min(0.011, speech_rms * (0.045 * min(1.25, strength))))
    breath = breath * (target_rms / b_rms)

    gap = np.zeros(max(1, int(sr * 0.045)), dtype=np.float32)
    return np.concatenate([breath, gap]).astype(np.float32)


def _deterministic_seed(text: str) -> int:
    digest = hashlib.sha1((text or "laplume").encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little")


def apply_voice_transform(audio: np.ndarray, sr: int,
                          fx: VoiceTransform | dict | None) -> tuple[np.ndarray, int]:
    """Apply full Studio Vocal DSP chain to mono float32 *audio*."""
    transform = VoiceTransform.from_dict(fx)
    if transform.is_neutral() or audio is None or len(audio) < 64 or sr <= 0:
        return audio, sr
    out = np.asarray(audio, dtype=np.float32)
    if out.ndim > 1:
        out = out.mean(axis=1)
    if transform.needs_praat():
        try:
            out = _apply_parselmouth(out, sr, transform)
        except ImportError:
            out = _apply_fallback(out, sr, transform)
        except Exception as exc:
            log.warning("Transformation vocale Parselmouth échouée (%s), repli numpy.", exc)
            out = _apply_fallback(out, sr, transform)
    if len(out) == 0:
        return audio, sr
    if transform.breathiness > 0:
        out = _apply_breathiness(out, sr, transform.breathiness)
    if transform.double_voice > 0:
        out = _apply_double_voice(out, sr, transform.double_voice)
    out = _apply_pedalboard_chain(out, sr, transform)
    out = smooth_audio(out, sr)
    if transform.volume_pct != 100:
        out = out * (transform.volume_pct / 100.0)
    out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
    peak = float(np.max(np.abs(out)))
    if peak > 0.98:
        out = out * (0.98 / peak)
    return np.clip(out, -1.0, 1.0).astype(np.float32), sr


def humanize_audio(audio: np.ndarray, sr: int, level: str = "naturel",
                   text: str = "") -> tuple[np.ndarray, int]:
    """Transparent humanization: subtle per-sentence tempo variation + soft breaths on long sentences."""
    strength = _HUMANIZE_STRENGTH.get((level or "off").lower(), 0.0)
    if strength <= 0.0 or audio is None or len(audio) < 128 or sr <= 0:
        return audio, sr

    out = np.asarray(audio, dtype=np.float32)
    if out.ndim > 1:
        out = out.mean(axis=1)

    seed = _deterministic_seed(text)
    rng = np.random.default_rng(seed)

    tempo_delta = float(rng.uniform(-0.02, 0.02)) * min(1.25, strength)
    if abs(tempo_delta) >= 0.012 and len(out) > sr * 0.4:
        out = time_stretch(out, sr, 1.0 + tempo_delta)

    if len((text or "").strip()) >= LONG_SENTENCE_BREATH_CHARS:
        speech_rms = float(np.sqrt(np.mean(out * out)))
        if speech_rms > 0.01:
            breath = _synthesize_soft_breath(sr, speech_rms, seed ^ 0x5A5A, strength)
            out = np.concatenate([breath, out])

    out = smooth_audio(out, sr)
    peak = float(np.max(np.abs(out)))
    if peak > 0.98:
        out = out * (0.98 / peak)
    return np.clip(out, -1.0, 1.0).astype(np.float32), sr


# ── Harmonization (same loudness for every voice) ────────────────────────────
TARGET_LOUDNESS = -18.0           # LUFS
HARMONIZE_GAIN = (-24.0, 24.0)    # dB


def _k_weighting(audio: np.ndarray, sr: int) -> np.ndarray:
    """ITU-R BS.1770 filter: follows the ear, which hears high voices louder than low ones."""
    from scipy.signal import lfilter
    out = np.asarray(audio, dtype=np.float64)
    # High shelf (+4 dB above ~1.7 kHz), then high-pass at 38 Hz.
    k, q = math.tan(math.pi * 1681.974450955533 / sr), 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    out = lfilter([(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0],
                  [1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0], out)
    k, q = math.tan(math.pi * 38.13547087602444 / sr), 0.5003270373238773
    a0 = 1 + k / q + k * k
    return lfilter([1, -2, 1], [1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0], out)


def speech_loudness(audio: np.ndarray, sr: int) -> float | None:
    """Perceived loudness of the speech in LUFS, pauses left out; None for silence."""
    if audio is None or len(audio) == 0 or sr < 8000:
        return None
    power = _k_weighting(audio, sr) ** 2
    size, hop = min(len(power), int(0.4 * sr)), max(1, int(0.1 * sr))
    total = np.concatenate([[0.0], np.cumsum(power)])
    starts = np.arange(0, len(power) - size + 1, hop)
    blocks = (total[starts + size] - total[starts]) / size
    blocks = blocks[blocks > 10 ** ((-60 + 0.691) / 10)]
    if not len(blocks):
        return None
    blocks = blocks[blocks >= 0.1 * blocks.mean()]
    return float(-0.691 + 10 * math.log10(blocks.mean()))


def harmonize_audio(audio: np.ndarray, sr: int) -> np.ndarray:
    """Raise a faint passage and lower a loud one to the common level."""
    level = speech_loudness(audio, sr)
    if level is None:
        return audio
    gain = max(HARMONIZE_GAIN[0], min(HARMONIZE_GAIN[1], TARGET_LOUDNESS - level))
    return apply_gain(audio, 10 ** (gain / 20))


def postprocess_audio(audio: np.ndarray, sr: int, fx: VoiceTransform | dict | None = None,
                      humanize: str = "off", text: str = "",
                      harmonize: bool = False) -> tuple[np.ndarray, int]:
    """Full post-processing chain: Studio Vocal DSP, humanization, harmonization, then the voice volume.

    The volume comes last: every earlier step levels the loudness again.
    """
    if audio is None or len(audio) == 0 or sr <= 0:
        return audio, sr
    transform = VoiceTransform.from_dict(fx)
    volume, transform.volume_pct = transform.volume_pct, 100
    audio, sr = apply_voice_transform(audio, sr, transform)
    if humanize and humanize != "off":
        audio, sr = humanize_audio(audio, sr, level=humanize, text=text)
    if harmonize:
        audio = harmonize_audio(audio, sr)
    if volume != 100:
        audio = apply_gain(audio, volume / 100.0)
    return audio, sr
