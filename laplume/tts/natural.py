"""Natural local voices: Pocket TTS (CPU) and Kyutai TTS (GPU)."""
from __future__ import annotations

from laplume.storage import paths

from .base import EngineError, SynthRequest, register
from .isolated import IsolatedEngine

KYUTAI_VOICES = "unmute-prod-website"


class PocketEngine(IsolatedEngine):
    """Kyutai Pocket TTS (weights CC BY 4.0) — default without a graphics card.

    The 6-layer « french » model is used rather than « french_24l »: Kyutai's
    own figures give it a lower error rate and better quality, and it is faster.
    Voice cloning needs Kyutai's gated weights (Hugging Face account), so only
    the built-in French voice is offered.
    """

    name = "pocket"
    label = "Pocket TTS (processeur)"
    env = "cpu"
    language = "french"
    max_chars = 260
    speed_range = (1.0, 1.0)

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
        if not voice.get("prompt"):
            raise EngineError("Voix Pocket TTS sans référence.")
        return {"voice": voice, "language": self.language}


class KyutaiEngine(IsolatedEngine):
    """Kyutai TTS 1.6B en/fr (weights CC BY 4.0) — optional, long narration on a graphics card."""

    name = "kyutai"
    label = "Kyutai TTS (narration longue)"
    env = "gpu"
    max_chars = 500
    speed_range = (1.0, 1.0)

    def system_voices(self) -> list[dict]:
        return [
            {"id": "KYUTAI::fabien", "name": "Fabien — masculin", "engine": self.name, "language": "fr",
             "gender": "homme", "prompt": f"{KYUTAI_VOICES}/fabieng-enhanced-v2.wav"},
            {"id": "KYUTAI::developpeuse", "name": "Claire — féminine", "engine": self.name, "language": "fr",
             "gender": "femme", "prompt": f"{KYUTAI_VOICES}/developpeuse-3.wav"},
        ]


class VoiceCloneEngine(IsolatedEngine):
    """Zero-shot voice cloning on NVIDIA GPU from any recorded WAV sample."""

    name = "clone"
    label = "Voix clonée (GPU NVIDIA)"
    env = "clone"
    max_chars = 280
    speed_range = (1.0, 1.0)

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        v = dict(voice)
        if v.get("speaker_wav"):
            v["speaker_wav"] = paths.from_portable(v["speaker_wav"])
        return {"voice": v, "language": request.language or "fr"}


POCKET = register(PocketEngine())
KYUTAI = register(KyutaiEngine())
CLONE = register(VoiceCloneEngine())
