"""Piper — free local French voices, works offline."""
from __future__ import annotations

import threading
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

from laplume.storage import paths

from .base import Audio, Engine, EngineError, SynthRequest, finish_audio, register, smooth_audio, trim_silence

HF_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
# (display name, model key, HuggingFace folder, gender)
PIPER_FR_CATALOG: list[tuple[str, str, str, str]] = [
    ("Siwis — féminine (hors connexion)", "fr_FR-siwis-medium", "fr/fr_FR/siwis/medium/", "femme"),
    ("Tom — masculin (hors connexion)", "fr_FR-tom-medium", "fr/fr_FR/tom/medium/", "homme"),
    ("Sophie — hors connexion", "fr_FR-upmc-medium", "fr/fr_FR/upmc/medium/", "femme"),
]


def model_location(key: str) -> Path | None:
    """Where a catalogue model is installed (bundled or downloaded), if anywhere."""
    for folder in (paths.BUNDLED_PIPER_DIR, paths.USER_PIPER_DIR):
        onnx = folder / f"{key}.onnx"
        if onnx.exists() and onnx.with_suffix(".onnx.json").exists():
            return onnx
    return None


def download_model(key: str, hf_folder: str, progress: Callable[[int], None],
                   cancel: threading.Event) -> Path:
    """Download one catalogue voice into %APPDATA%. Returns the .onnx path."""
    paths.USER_PIPER_DIR.mkdir(parents=True, exist_ok=True)
    files = (f"{key}.onnx", f"{key}.onnx.json")
    for index, name in enumerate(files):
        dest = paths.USER_PIPER_DIR / name
        part = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(HF_BASE + hf_folder + name, timeout=30) as resp, open(part, "wb") as out:
            total = int(resp.headers.get("Content-Length", 0)) or 1
            done = 0
            while chunk := resp.read(65536):
                if cancel.is_set():
                    out.close()
                    part.unlink(missing_ok=True)
                    raise EngineError("Téléchargement annulé.")
                out.write(chunk)
                done += len(chunk)
                progress(int((index + done / total) / len(files) * 100))
        part.replace(dest)
    return paths.USER_PIPER_DIR / files[0]


class PiperEngine(Engine):
    """Local neural voices through piper-tts."""

    name = "piper"
    label = "Piper (local)"
    module = "piper"

    def __init__(self) -> None:
        self._cache: dict[str, object] = {}
        self._lock = threading.Lock()

    def unavailable_reason(self) -> str:
        return "Piper est indisponible. Installez-le avec : pip install piper-tts"

    def system_voices(self) -> list[dict]:
        voices = []
        for display, key, _, gender in PIPER_FR_CATALOG:
            onnx = model_location(key)
            if onnx:
                voices.append({
                    "id": f"PIPER::{key}", "name": display, "engine": self.name, "language": "fr",
                    "gender": gender, "path": paths.to_portable(onnx),
                    "config_path": paths.to_portable(onnx.with_suffix(".onnx.json")),
                })
        return voices

    def _model(self, voice: dict):
        onnx = paths.from_portable(voice.get("path", ""))
        cfg = paths.from_portable(voice.get("config_path", "")) or onnx + ".json"
        if not onnx or not Path(onnx).exists():
            raise EngineError(f"Modèle Piper introuvable : {Path(onnx).name or voice.get('name')}")
        with self._lock:
            if onnx not in self._cache:
                try:
                    from piper import PiperVoice
                except Exception as exc:
                    raise EngineError("Le moteur Piper ne se charge pas (onnxruntime).\n"
                                      f"Détail : {exc}") from exc
                self._cache[onnx] = PiperVoice.load(onnx, config_path=cfg)
            return self._cache[onnx]

    def synthesize(self, voice: dict, request: SynthRequest) -> Audio:
        from piper import SynthesisConfig
        model = self._model(voice)
        config = SynthesisConfig(length_scale=1.0 / self.clamp_speed(request.speed),
                                 noise_scale=0.667, noise_w_scale=0.8)
        parts = []
        for chunk in model.synthesize(request.text, syn_config=config):
            if request.stop.is_set():
                break
            parts.append(chunk.audio_float_array)
        audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        sr = model.config.sample_rate
        audio = trim_silence(audio, sr)
        return finish_audio(smooth_audio(audio, sr), request.volume), sr

    def warm_up(self, voice: dict) -> None:
        self._model(voice)


ENGINE = register(PiperEngine())
