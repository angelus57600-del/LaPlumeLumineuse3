"""Which voice reads which segment, and with which prosody.

Rules agreed with the user:
- narrator → main voice; dialogue → male/female voice when set; emotions on top;
- live AI reading: per-character choice when set in the character sheet,
  otherwise the automatic rule above;
- the cloned voice is never given to a character automatically.
"""
from __future__ import annotations

from dataclasses import dataclass

from laplume.core.analysis import EMOTION_PROSODY, detect_emotion
from laplume.core.segmentation import Segment, detect_speaker_gender, is_dialogue

from .base import SynthRequest
from .catalog import VoiceCatalog


@dataclass
class ReadingParams:
    """Global reading settings taken from the interface."""

    speed: float = 1.0
    volume: float = 0.95
    emotion_mode: bool = True
    cinematic_mode: bool = False
    language: str = "fr"


class VoiceResolver:
    """Resolve the voice and prosody of each segment."""

    def __init__(self, catalog: VoiceCatalog, main_voice_id: str, male_id: str = "",
                 female_id: str = "", narrator_id: str = "",
                 character_voices: dict[str, str] | None = None,
                 character_genders: dict[str, str] | None = None,
                 character_merges: dict[str, str] | None = None,
                 character_ignored: set[str] | None = None) -> None:
        self.catalog = catalog
        self.main_voice_id = main_voice_id
        self.male_id = male_id
        self.female_id = female_id
        self.narrator_id = narrator_id
        self.character_voices = dict(character_voices or {})
        self.character_genders = dict(character_genders or {})
        self.character_merges = dict(character_merges or {})
        self.character_ignored = set(character_ignored or set())

    def main_voice(self) -> dict | None:
        """The narrator/main voice chosen for the book or settings (or a fallback)."""
        return (self.catalog.get(self.narrator_id)
                or self.catalog.get(self.main_voice_id)
                or self.catalog.fast_voice())

    def _canonical_speaker(self, speaker: str) -> str:
        seen: set[str] = set()
        cur = speaker
        while cur in self.character_merges and cur not in seen:
            seen.add(cur)
            cur = self.character_merges[cur]
        return cur

    def voice_for(self, seg: Segment) -> dict | None:
        """Voice of one segment (live meta, per-character sheet, then gender/narrator)."""
        forced = self.catalog.get(seg.meta.get("voice_id", "")) if seg.meta.get("force_voice") else None
        if forced:
            return forced
        seg_type = seg.meta.get("type", "")
        raw_speaker = seg.meta.get("speaker") or seg.speaker
        speaker = self._canonical_speaker(raw_speaker) if raw_speaker else ""
        if seg_type == "narration" or speaker == "Narrateur":
            return self.main_voice()
        if speaker and speaker not in self.character_ignored and speaker != "Inconnu":
            chosen = self.catalog.get(self.character_voices.get(speaker, ""))
            if chosen:
                return chosen
            g_override = self.character_genders.get(speaker, "")
            if g_override in ("M", "F"):
                gv = self.catalog.get(self.male_id if g_override == "M" else self.female_id)
                if gv:
                    return gv
        if seg_type == "dialogue" or is_dialogue(seg.text):
            gender = seg.meta.get("gender") or detect_speaker_gender(seg.text)
            gender_voice = self.catalog.get(self.male_id if gender == "M" else
                                            self.female_id if gender == "F" else "")
            if gender_voice:
                return gender_voice
        return self.main_voice()

    def request_for(self, seg: Segment, params: ReadingParams) -> SynthRequest:
        """Build the synthesis request: speed/pitch from emotion and cinema mode."""
        emotion = seg.meta.get("emotion") or (detect_emotion(seg.text) if params.emotion_mode else "")
        speed, pitch = params.speed, "+0Hz"
        if params.emotion_mode and emotion in EMOTION_PROSODY:
            multiplier, pitch = EMOTION_PROSODY[emotion]
            speed *= multiplier
        if params.cinematic_mode and ("!" in seg.text or "…" in seg.text or "..." in seg.text):
            speed *= 0.95
        return SynthRequest(text=seg.text, speed=speed, volume=params.volume, pitch=pitch,
                            emotion=emotion if params.emotion_mode else "", language=params.language)

    def cinematic_pause(self, seg: Segment, params: ReadingParams) -> float:
        """Pause after a segment, longer in cinematic mode."""
        if params.cinematic_mode and seg.pause > 0:
            return seg.pause * 1.6
        return seg.pause
