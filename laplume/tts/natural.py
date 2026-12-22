"""Natural local voices: Pocket TTS (CPU) and Kyutai TTS (GPU)."""
from __future__ import annotations

from laplume.storage import paths

from .base import EngineError, SynthRequest, register
from .isolated import IsolatedEngine

KYUTAI_VOICES = "unmute-prod-website"


def preferred_clone_index() -> int:
    """Prefer the installed GPU engine when Pocket only has standard voices."""
    from .isolated import env_ready, has_nvidia_gpu
    weights = paths.HF_CACHE_DIR / "models--kyutai--pocket-tts"
    if any(weights.glob("snapshots/*/languages/french/model.safetensors")):
        return 0
    return int(env_ready("qwen") and has_nvidia_gpu())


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

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        reference = voice.get("speaker_wav") or voice.get("prompt")
        if not reference:
            raise EngineError("Enregistrement de référence manquant.")
        return {"voice": {"prompt": paths.from_portable(reference)}, "language": "French"}


QWEN_CLONE = register(QwenCloneEngine())
POCKET = register(PocketEngine())
KYUTAI = register(KyutaiEngine())
