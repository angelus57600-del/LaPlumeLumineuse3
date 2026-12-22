"""Qwen3-TTS VoiceDesign engine wrapper and background worker for Studio Vocal."""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .base import Audio, EngineError, SynthRequest, decode_audio_file, remove_quietly, temp_audio_path
from .isolated import IsolatedEngine

log = logging.getLogger(__name__)


class QwenVoiceDesignEngine(IsolatedEngine):
    """Isolated Qwen3-TTS 1.7B VoiceDesign engine (not a reading engine; used by Studio Vocal)."""

    name = "qwen_design"
    label = "Qwen3-TTS VoiceDesign (création IA)"
    env = "qwen"
    heavy = True
    language = "French"

    def synthesize(self, voice: dict, request: SynthRequest) -> Audio:
        raise EngineError("Utilisez generate_design() pour créer une voix avec Qwen3-TTS VoiceDesign.")

    def generate_design(self, text: str, instruct: str, language: str = "French") -> Audio:
        if not self.available():
            raise EngineError(self.unavailable_reason())
        out = temp_audio_path(".wav")
        try:
            self.client.request({
                "op": "design",
                "text": text,
                "instruct": instruct,
                "language": language,
                "out": out,
            })
            audio, sr = decode_audio_file(out)
        finally:
            remove_quietly(out)
        return audio, sr


QWEN_DESIGN_ENGINE = QwenVoiceDesignEngine()


class VoiceDesignWorker(QThread):
    """Run Qwen3-TTS VoiceDesign in a background thread and return (audio, sr)."""

    ready = Signal(object, int)    # numpy float32 array, sample_rate
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, text: str, instruct: str, language: str = "French",
                 engine: QwenVoiceDesignEngine = QWEN_DESIGN_ENGINE) -> None:
        super().__init__()
        self.text = text.strip()
        self.instruct = instruct.strip()
        self.language = language
        self.engine = engine

    def run(self) -> None:
        try:
            self.status.emit("Génération de la voix IA avec Qwen3-TTS VoiceDesign…")
            audio, sr = self.engine.generate_design(self.text, self.instruct, self.language)
            self.ready.emit(audio, int(sr))
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            log.exception("Erreur Qwen3-TTS VoiceDesign")
            self.failed.emit(f"Génération impossible : {exc}")


def build_voice_description(voice_type: str, age: str, tone: str) -> str:
    """Build a natural French VoiceDesign prompt from the 3 quick selectors."""
    parts = [f"Une voix française {voice_type.lower()}"]
    if age:
        parts.append(f"d'âge {age.lower()}")
    if tone:
        parts.append(f"à la tonalité {tone.lower()}")
    return ", ".join(parts) + ", chaleureuse, naturelle et expressive."
