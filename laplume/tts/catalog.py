"""Voice catalogue: engine voices + the user's custom voices, by id."""
from __future__ import annotations

import os

from laplume.storage import paths
from laplume.storage.config import VOICE_ENGINES, Config

from .base import Engine, all_engines, get_engine
from .isolated import has_nvidia_gpu

LANGUAGES: list[tuple[str, str]] = [
    ("Français", "fr"), ("Anglais (US)", "en-US"), ("Anglais (UK)", "en-GB"), ("Allemand", "de"),
    ("Espagnol", "es"), ("Italien", "it"), ("Portugais (BR)", "pt-BR"), ("Japonais", "ja"),
    ("Chinois (mandarin)", "zh-CN"),
]
# Engines used for the fast narrator voice / automatic fallback, in order.
FAST_ENGINE_ORDER = ("edge", "pocket", "kyutai", "piper")
GPU_ONLY_ENGINES = ("kyutai",)
# Most natural free voice per language, used until the user picks one.
NATURAL_DEFAULTS = {"fr": "EDGE::fr-FR-VivienneMultilingualNeural", "en-US": "EDGE::en-US-JennyNeural",
                    "en-GB": "EDGE::en-GB-SoniaNeural", "de": "EDGE::de-DE-KatjaNeural",
                    "es": "EDGE::es-ES-ElenaNeural", "it": "EDGE::it-IT-ElsaNeural"}


class VoiceCatalog:
    """Every voice the user can pick, rebuilt when settings change."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.voices: dict[str, dict] = {}
        self._dynamic: dict[str, dict] = {}
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the catalogue from engines and config."""
        voices: dict[str, dict] = {}
        for engine in all_engines():
            installable = hasattr(engine, "install_commands")
            if engine.name in GPU_ONLY_ENGINES and not has_nvidia_gpu():
                continue
            if engine.available() or installable:
                for voice in engine.system_voices():
                    voices[voice["id"]] = {**voice, "is_custom": False, "to_install": not engine.available(),
                                           "slow": engine.slow}
        for engine_name in VOICE_ENGINES:
            for voice in self.config.custom_voices(engine_name):
                if voice.get("id"):
                    voices[voice["id"]] = {**voice, "engine": engine_name, "is_custom": True, "slow": False}
        voices.update(self._dynamic)
        self.voices = voices

    def register(self, voice: dict) -> None:
        """Add a voice built at run time (voice described in the character sheet)."""
        self._dynamic[voice["id"]] = voice
        self.voices[voice["id"]] = voice

    def needs_install(self, voice: dict | None) -> bool:
        """True when the voice's engine can be installed but is not yet."""
        engine = self.engine_of(voice)
        return bool(engine and hasattr(engine, "install_commands") and not engine.available())

    # ── Queries ──────────────────────────────────────────────────────────────
    def get(self, voice_id: str) -> dict | None:
        """Voice by id, or None."""
        return self.voices.get(voice_id or "")

    def engine_of(self, voice: dict | None) -> Engine | None:
        """Engine instance of a voice."""
        return get_engine(voice.get("engine", "")) if voice else None

    def is_slow(self, voice_id: str) -> bool:
        """True for the cloned voice (never chosen automatically)."""
        engine = self.engine_of(self.get(voice_id))
        return bool(engine and engine.slow)

    def is_usable(self, voice: dict | None) -> bool:
        """True when the voice's engine is installed and its files exist."""
        engine = self.engine_of(voice)
        if not engine or not engine.available():
            return False
        for key in ("path", "speaker_wav"):
            value = voice.get(key)
            if value and not os.path.exists(paths.from_portable(value)):
                return False
        return True

    def ordered(self, language: str = "") -> list[dict]:
        """Voices for menus: requested language first, then the others."""
        def key(v: dict) -> tuple:
            engine_rank = [e.name for e in all_engines()].index(v["engine"]) if get_engine(v["engine"]) else 99
            return (0 if not language or v.get("language", "fr") == language else 1, engine_rank,
                    v.get("name", ""))
        # The bundled Piper voice is only the automatic offline fallback: not offered.
        offered = [v for v in self.voices.values() if v.get("is_custom") or v["engine"] != "piper"]
        return sorted(offered, key=key)

    def fast_voice(self, language: str = "fr") -> dict | None:
        """A quick voice (never the cloned one) for narration and fallbacks."""
        candidates = [v for v in self.voices.values() if self.is_usable(v)]
        for engine in FAST_ENGINE_ORDER:
            for want_lang in (True, False):
                for voice in candidates:
                    if voice["engine"] == engine and (not want_lang or voice.get("language", "fr") == language):
                        return voice
        return None

    def default_voice(self, language: str = "fr") -> dict | None:
        """Selected voice when usable, otherwise a fast reliable fallback."""
        selected = self.get(self.config.get("selected_voice", ""))
        if selected and (self.is_usable(selected) or self.needs_install(selected)):
            return selected
        natural = self.get(NATURAL_DEFAULTS.get(language, ""))
        return natural if natural and self.is_usable(natural) else self.fast_voice(language)

    def offline_voice(self, language: str = "fr") -> dict | None:
        """Local voice used when an online voice cannot be reached."""
        for engine in ("pocket", "piper"):
            for voice in self.voices.values():
                if voice["engine"] == engine and not voice.get("is_custom") and self.is_usable(voice):
                    return voice
        return None
