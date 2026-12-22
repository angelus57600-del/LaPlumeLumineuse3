"""Natural local voices: Pocket TTS (CPU) and Kyutai TTS (GPU)."""
from __future__ import annotations

import threading
from pathlib import Path

from laplume.storage import paths

from .base import (Audio, EngineError, SynthRequest, decode_audio_file, register, remove_quietly,
                   temp_audio_path)
from .isolated import IsolatedEngine

KYUTAI_VOICES = "unmute-prod-website"


def preferred_clone_index() -> int:
    """Prefer the installed GPU engine when Pocket only has standard voices."""
    from .isolated import env_ready, has_nvidia_gpu
    if _pocket_can_clone():
        return 0
    # Pocket installed without its cloning files cannot be used: Qwen can still be installed on demand.
    return int(has_nvidia_gpu() and (env_ready("qwen") or POCKET.available()))


def _pocket_can_clone() -> bool:
    weights = paths.HF_CACHE_DIR / "models--kyutai--pocket-tts"
    return any(weights.glob("snapshots/*/languages/french/model.safetensors"))


def clone_engines() -> list[tuple[str, str, str]]:
    """Engines that can read with a recorded or AI-made voice: (name, label, why not usable or "")."""
    from .isolated import has_nvidia_gpu
    pocket = "" if _pocket_can_clone() or not POCKET.available() else "fichiers de clonage absents"
    qwen = "" if has_nvidia_gpu() else "carte NVIDIA requise"
    return [("pocket", "Pocket TTS (processeur)", pocket), ("qwen_clone", "Qwen3-TTS Base (NVIDIA)", qwen)]


class PocketEngine(IsolatedEngine):
    """Kyutai Pocket TTS (weights CC BY 4.0) — default without a graphics card.

    The 6-layer « french » model is used rather than « french_24l »: Kyutai's
    own figures give it a lower error rate and better quality, and it is faster.
    Voice cloning needs the separate authorized weights from Kyutai.
    """

    name = "pocket"
    label = "Pocket TTS (processeur)"
    env = "cpu"
    heavy = True
    language = "french"
    max_chars = 260
    speed_range = (0.5, 2.0)

    def system_voices(self) -> list[dict]:
        return [
            {"id": "POCKET::estelle", "name": "Estelle — féminine", "engine": self.name, "language": "fr",
             "gender": "femme", "prompt": "estelle"},
            {"id": "POCKET::cosette", "name": "Cosette — féminine (douce)", "engine": self.name, "language": "fr",
             "gender": "femme", "prompt": "cosette"},
            {"id": "POCKET::fantine", "name": "Fantine — féminine (posée)", "engine": self.name, "language": "fr",
             "gender": "femme", "prompt": "fantine"},
            {"id": "POCKET::marius", "name": "Marius — masculin", "engine": self.name, "language": "fr",
             "gender": "homme", "prompt": "marius"},
            {"id": "POCKET::jean", "name": "Jean — masculin (narration)", "engine": self.name, "language": "fr",
             "gender": "homme", "prompt": "jean"},
            {"id": "POCKET::paul", "name": "Paul — masculin (chaleureux)", "engine": self.name, "language": "fr",
             "gender": "homme", "prompt": "paul"},
        ]

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        prompt = voice.get("prompt") or voice.get("speaker_wav") or ""
        if not prompt:
            raise EngineError("Voix Pocket TTS sans référence.")
        resolved = paths.from_portable(prompt) if voice.get("is_custom") or voice.get("speaker_wav") else prompt
        return {"voice": {**voice, "prompt": resolved}, "language": self.language}


class KyutaiEngine(IsolatedEngine):
    """Kyutai TTS 1.6B en/fr (weights CC BY 4.0) — optional, long narration on a graphics card."""

    name = "kyutai"
    label = "Kyutai TTS (narration longue)"
    env = "gpu"
    heavy = True
    max_chars = 380
    speed_range = (0.5, 2.0)

    def system_voices(self) -> list[dict]:
        return [
            {"id": "KYUTAI::fabien", "name": "Fabien — masculin", "engine": self.name, "language": "fr",
             "gender": "homme", "prompt": f"{KYUTAI_VOICES}/fabieng-enhanced-v2.wav"},
            {"id": "KYUTAI::developpeuse", "name": "Claire — féminine", "engine": self.name, "language": "fr",
             "gender": "femme", "prompt": f"{KYUTAI_VOICES}/developpeuse-3.wav"},
        ]

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        prompt = voice.get("prompt") or voice.get("speaker_wav") or ""
        if not prompt:
            raise EngineError("Voix Kyutai TTS sans référence.")
        resolved = paths.from_portable(prompt) if voice.get("is_custom") or voice.get("speaker_wav") else prompt
        return {"voice": {**voice, "prompt": resolved}, "language": self.language}


class QwenCloneEngine(IsolatedEngine):
    name = "qwen_clone"
    label = "Qwen3-TTS Base (clonage NVIDIA)"
    env = "qwen"
    heavy = True
    slow = True
    max_chars = 260
    batch_size = 8               # as long as a single one; 16 fill the memory of a shared 12 GB card

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        reference = voice.get("speaker_wav") or voice.get("prompt")
        if not reference:
            raise EngineError("Enregistrement de référence manquant.")
        return {"voice": {"prompt": paths.from_portable(reference)}, "language": "French"}

    def synthesize_batch(self, jobs: list[tuple[dict, SynthRequest]]) -> list[Audio]:
        """Read several passages in one go; voices may differ."""
        if not self.available():
            raise EngineError(self.unavailable_reason())
        outs = [temp_audio_path(".wav") for _ in jobs]
        cancel_file = outs[0] + ".stop"
        finished = threading.Event()
        cancel = jobs[0][1].cancel
        if cancel is not None:
            def watch() -> None:
                while not finished.wait(0.1):
                    if cancel.is_set():
                        Path(cancel_file).touch()
                        return
            threading.Thread(target=watch, daemon=True).start()
        try:
            items = [{"text": request.text, "out": out, "voice": self.payload(voice, request)["voice"]}
                     for (voice, request), out in zip(jobs, outs)]
            self._ask({"op": "synth_batch", "language": "French", "items": items, "cancel": cancel_file})
            return [self._finish(*decode_audio_file(out), request) for (_voice, request), out in zip(jobs, outs)]
        finally:
            finished.set()
            for out in (*outs, cancel_file):
                remove_quietly(out)


QWEN_CLONE = register(QwenCloneEngine())
POCKET = register(PocketEngine())
KYUTAI = register(KyutaiEngine())
