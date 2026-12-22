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
from laplume.core.segmentation import NARRATOR, Segment, detect_speaker_gender, is_dialogue, strip_speaker_prefix

from .base import SynthRequest
from .catalog import VoiceCatalog
from .voice_fx import VoiceTransform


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
                 character_ignored: set[str] | None = None,
                 language: str = "fr",
                 narrator_fx: dict | None = None,
                 character_fx: dict[str, dict] | None = None,
                 humanize: str = "off") -> None:
        self.catalog = catalog
        self.main_voice_id = main_voice_id
        self.male_id = male_id
        self.female_id = female_id
        self.narrator_id = narrator_id
        self.character_voices = dict(character_voices or {})
        self.character_genders = dict(character_genders or {})
        self.character_merges = dict(character_merges or {})
        self.character_ignored = set(character_ignored or set())
        self.language = language
        self.narrator_fx = dict(narrator_fx or {})
        self.character_fx = dict(character_fx or {})
        self.humanize = humanize or "off"
        self._auto_character_voices: dict[str, str] = {}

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

    def _lookup_character_voice(self, speaker: str) -> str:
        if speaker in self.character_voices:
            return self.character_voices[speaker]
        low = speaker.lower()
        for name, vid in self.character_voices.items():
            if name.lower() == low:
                return vid
        return ""

    def _auto_voice_for_character(self, speaker: str, gender: str) -> dict | None:
        """Assign a stable, distinct voice to each character name automatically."""
        key = speaker.lower()
        cached_id = self._auto_character_voices.get(key)
        if cached_id:
            cached = self.catalog.get(cached_id)
            if cached:
                return cached
        main = self.main_voice()
        used = {v for v in (main["id"] if main else "", *self.character_voices.values(),
                            *self._auto_character_voices.values()) if v}
        # First character of a gender uses the configured male/female default if unused
        default_id = self.male_id if gender == "M" else self.female_id if gender == "F" else ""
        if default_id and default_id not in used:
            gv = self.catalog.get(default_id)
            if gv:
                self._auto_character_voices[key] = gv["id"]
                return gv
        distinct_fn = getattr(self.catalog, "distinct_voices", None)
        if callable(distinct_fn):
            pref_engine = main.get("engine", "") if main else ""
            pool = distinct_fn(self.language, gender, preferred_engine=pref_engine, exclude_ids=used)
            if pool:
                picked = pool[len(self._auto_character_voices) % len(pool)] if all(v["id"] in used for v in pool) else pool[0]
                self._auto_character_voices[key] = picked["id"]
                return picked
        if default_id:
            gv = self.catalog.get(default_id)
            if gv:
                self._auto_character_voices[key] = gv["id"]
                return gv
        return None

    def voice_for(self, seg: Segment) -> dict | None:
        """Voice of one segment (live meta, per-character sheet, then distinct auto/gender/narrator)."""
        forced = self.catalog.get(seg.meta.get("voice_id", "")) if seg.meta.get("force_voice") else None
        if forced:
            return forced
        seg_type = seg.meta.get("type", "")
        raw_speaker = seg.meta.get("speaker") or seg.speaker
        speaker = self._canonical_speaker(raw_speaker) if raw_speaker else ""
        if seg_type == "narration" or speaker == NARRATOR:
            return self.main_voice()
        if speaker and speaker not in self.character_ignored and speaker != "Inconnu":
            chosen = self.catalog.get(self._lookup_character_voice(speaker))
            if chosen:
                return chosen
            g_val = self.character_genders.get(speaker, "") or seg.meta.get("gender") or detect_speaker_gender(seg.text)
            auto_voice = self._auto_voice_for_character(speaker, g_val)
            if auto_voice:
                return auto_voice
        if seg_type == "dialogue" or is_dialogue(seg.text):
            gender = seg.meta.get("gender") or detect_speaker_gender(seg.text)
            gender_voice = self.catalog.get(self.male_id if gender == "M" else
                                            self.female_id if gender == "F" else "")
            if gender_voice:
                return gender_voice
        return self.main_voice()

    def fx_for(self, seg: Segment) -> VoiceTransform:
        """Post-processing transform for *seg* (explicit character/narrator override, or Studio voice FX)."""
        seg_type = seg.meta.get("type", "")
        raw_speaker = seg.meta.get("speaker") or seg.speaker
        speaker = self._canonical_speaker(raw_speaker) if raw_speaker else ""
        override: VoiceTransform | None = None
        if seg_type == "narration" or speaker == NARRATOR or not speaker:
            cand = VoiceTransform.from_dict(self.narrator_fx)
            if not cand.is_neutral():
                override = cand
        else:
            raw_fx = self.character_fx.get(speaker)
            if raw_fx is None:
                low = speaker.lower()
                raw_fx = next((v for k, v in self.character_fx.items() if k.lower() == low), None)
            if raw_fx:
                cand = VoiceTransform.from_dict(raw_fx)
                if not cand.is_neutral():
                    override = cand
        if override is not None:
            return override
        voice = self.voice_for(seg)
        if voice and voice.get("studio_fx"):
            return VoiceTransform.from_dict(voice["studio_fx"])
        return VoiceTransform()

    def request_for(self, seg: Segment, params: ReadingParams) -> SynthRequest:
        """Build the synthesis request: speed/pitch from emotion and cinema mode.

        Always strips any leading ``Nom :`` prefix so the character name is
        never spoken aloud by the TTS engine.
        """
        spoken_text = seg.text if seg.meta.get("prefix_processed") else strip_speaker_prefix(seg.text)
        emotion = seg.meta.get("emotion") or (detect_emotion(spoken_text) if params.emotion_mode else "")
        speed, pitch, volume = params.speed, "+0Hz", params.volume
        if params.emotion_mode and emotion in EMOTION_PROSODY:
            multiplier, pitch = EMOTION_PROSODY[emotion]
            speed *= multiplier
            if emotion == "chuchotement":
                volume *= 0.78
            elif emotion == "colère":
                volume = min(1.5, volume * 1.12)
        if params.cinematic_mode and ("!" in spoken_text or "…" in spoken_text or "..." in spoken_text):
            speed *= 0.95
        fx = self.fx_for(seg)
        return SynthRequest(text=spoken_text, speed=speed, volume=volume, pitch=pitch,
                            emotion=emotion if params.emotion_mode else "", language=params.language,
                            voice_fx=None if fx.is_neutral() else fx.to_dict(),
                            humanize=self.humanize)

    def cinematic_pause(self, seg: Segment, params: ReadingParams) -> float:
        """Pause after a segment, scaled by cinematic mode and per-voice pause_scale."""
        pause = seg.pause * 1.6 if (params.cinematic_mode and seg.pause > 0) else seg.pause
        if pause > 0:
            pause *= self.fx_for(seg).pause_scale
        return pause
