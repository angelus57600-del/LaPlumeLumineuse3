"""Qwen3-TTS VoiceDesign engine wrapper and background worker for Studio Vocal."""
from __future__ import annotations

import logging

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
        raise EngineError("Utilisez generate_designs() pour créer une voix avec Qwen3-TTS VoiceDesign.")

    def generate_designs(self, text: str, instruct: str, language: str = "French",
                         seed: int = 0, count: int = 1) -> list[Audio]:
        """*count* different voices for the same description; the same seed gives them again."""
        if not self.available():
            raise EngineError(self.unavailable_reason())
        outs = [temp_audio_path(".wav") for _ in range(max(1, count))]
        try:
            self.client.request({"op": "design", "text": text, "instruct": instruct, "language": language,
                                 "seed": int(seed), "outs": outs})
            return [decode_audio_file(out) for out in outs]
        finally:
            for out in outs:
                remove_quietly(out)


QWEN_DESIGN_ENGINE = QwenVoiceDesignEngine()


class VoiceDesignWorker(QThread):
    """Run Qwen3-TTS VoiceDesign in a background thread."""

    ready = Signal(list)           # [(audio, sample_rate), ...], one per variant
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, text: str, instruct: str, language: str = "French",
                 seed: int = 0, count: int = 1, engine: QwenVoiceDesignEngine = QWEN_DESIGN_ENGINE) -> None:
        super().__init__()
        self.text = text.strip()
        self.instruct = instruct.strip()
        self.language = language
        self.seed, self.count = seed, count
        self.engine = engine

    def run(self) -> None:
        try:
            self.status.emit("Génération de la voix IA avec Qwen3-TTS VoiceDesign…")
            self.ready.emit(self.engine.generate_designs(self.text, self.instruct, self.language,
                                                         self.seed, self.count))
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            log.exception("Erreur Qwen3-TTS VoiceDesign")
            self.failed.emit(f"Génération impossible : {exc}")


# Choices of the Studio: French label -> (French wording, English wording sent to the model).
# The model was mostly trained on English and Chinese descriptions; precise ages and registers
# are what separates a child, an old man or a creature from a plain adult voice.
FREE_TYPE = "Libre (description seule)"
VOICE_TYPES: dict[str, tuple[str, str]] = {
    "Masculine": ("masculine", "male"),
    "Féminine": ("féminine", "female"),
    "Androgyne": ("androgyne, ni masculine ni féminine", "androgynous, gender-ambiguous"),
    "Fée / Lutin": ("de petite fée malicieuse", "tiny mischievous fairy, squeaky, playful, sing-song cartoon"),
    "Monstre / Créature": ("de créature monstrueuse", "huge monstrous creature, growling, guttural, inhuman"),
    "Sorcière / Sorcier": ("de vieille sorcière", "old cackling witch, creaky, shrill, theatrical"),
    "Robot / Machine": ("de robot", "robot, flat monotone, mechanical, emotionless, evenly timed syllables"),
    "Dessin animé": ("de personnage de dessin animé", "exaggerated cartoon character, bouncy, very animated"),
    FREE_TYPE: ("", ""),
}
VOICE_AGES: dict[str, tuple[str, str]] = {
    "Adulte": ("adulte (40 ans)", "adult, about 40 years old"),
    "Jeune adulte": ("jeune adulte (22 ans)", "young adult, about 22 years old"),
    "Adolescent": ("adolescent (15 ans)", "teenager, 15 years old, youthful, not yet an adult voice"),
    "Enfant": ("enfant (8 ans)", "child, 8 years old, small high-pitched childish voice, not an adult"),
    "Petit enfant": ("petit enfant (5 ans)",
                     "very young child, 5 years old, tiny high-pitched voice, clumsy pronunciation, not an adult"),
    "Senior / Âgé": ("âgé (75 ans)", "elderly, 75 years old, aged trembling voice, slow"),
    "Très âgé": ("très âgé (90 ans)", "very old, 90 years old, frail, shaky, breathless voice"),
}
VOICE_TONES: dict[str, tuple[str, str]] = {
    "Naturelle": ("naturelle", ""),
    "Grave": ("grave", "low-pitched"),
    "Très grave": ("très grave", "extremely deep bass"),
    "Claire": ("claire", "bright, clear"),
    "Aiguë": ("aiguë", "high-pitched"),
    "Très aiguë": ("très aiguë", "extremely high-pitched"),
}
VOICE_TEXTURES: dict[str, tuple[str, str]] = {
    "Naturel": ("", ""),
    "Rauque": ("rauque", "raspy, gravelly"),
    "Soufflé / Doux": ("soufflé et doux", "breathy, soft, intimate"),
    "Nasillard": ("nasillard", "nasal"),
    "Velouté": ("velouté", "smooth, velvety"),
    "Puissant": ("puissant", "powerful, booming, resonant"),
    "Fragile": ("fragile", "thin, fragile, wavering"),
}
VOICE_MOODS: dict[str, tuple[str, str]] = {
    "Chaleureux": ("chaleureux et expressif", "warm, expressive storyteller"),
    "Joyeux": ("joyeux et énergique", "cheerful, energetic"),
    "Calme": ("calme et posé", "calm, composed, slow-paced"),
    "Mystérieux": ("mystérieux", "mysterious, hushed, suspenseful"),
    "Menaçant": ("menaçant", "menacing, cold, threatening"),
    "Timide": ("timide et hésitant", "shy, hesitant"),
    "Autoritaire": ("autoritaire", "authoritative, commanding"),
    "Moqueur": ("moqueur", "sarcastic, mocking"),
    "Triste": ("triste", "sad, melancholic"),
}


def build_voice_description(voice_type: str, age: str, tone: str, texture: str = "", mood: str = "") -> str:
    """French description shown in the Studio."""
    kind = VOICE_TYPES.get(voice_type, (voice_type.lower(), ""))[0]
    parts = [f"Une voix française {kind}".strip()]
    for prefix, table, choice in (("d'âge ", VOICE_AGES, age), ("à la tonalité ", VOICE_TONES, tone),
                                  ("au timbre ", VOICE_TEXTURES, texture), ("au ton ", VOICE_MOODS, mood)):
        wording = table.get(choice, (choice.lower(), ""))[0]
        if wording:
            parts.append(prefix + wording)
    return ", ".join(parts) + "."


def build_voice_prompt(voice_type: str, age: str, tone: str, texture: str, mood: str, description: str) -> str:
    """What the model receives: the choices in English, then the description written by the user."""
    description = description.strip()
    if voice_type == FREE_TYPE:
        return description
    traits = [table.get(choice, ("", ""))[1] for table, choice in (
        (VOICE_TYPES, voice_type), (VOICE_AGES, age), (VOICE_TONES, tone),
        (VOICE_TEXTURES, texture), (VOICE_MOODS, mood))]
    prompt = "Voice: " + "; ".join(t for t in traits if t) + ". Speaks native French."
    automatic = build_voice_description(voice_type, age, tone, texture, mood)
    return prompt if description in ("", automatic) else f"{prompt} {description}"
