"""Live AI reading: each line gets its speaker's voice and emotion.

This is the improved v2 « récente » version that was written but never
connected (narrator on a fast voice when the main voice is the slow cloned
one, cloned voice pre-heated, short pieces for the cloned voice). It runs in
a QThread and reports only through signals — no widget is touched here.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from PySide6.QtCore import QThread, Signal

from laplume.core.analysis import NARRATOR, analyze_for_live_reading
from laplume.core.segmentation import CLONED_VOICE_SEGMENT_CHARS, Segment, split_segments

from .base import EngineError, get_engine
from .catalog import VoiceCatalog

log = logging.getLogger(__name__)


def assign_voices(segments: list[Segment], analyzed: list[dict], catalog: VoiceCatalog,
                  main_voice_id: str, male_id: str, female_id: str,
                  character_voices: dict[str, str], language: str = "fr",
                  designs: dict[str, str] | None = None, book: str = "",
                  narrator_id: str = "",
                  character_genders: dict[str, str] | None = None,
                  character_merges: dict[str, str] | None = None,
                  character_ignored: set[str] | None = None) -> tuple[list[Segment], dict]:
    """Return copies of *segments* with a forced voice and emotion in ``meta``."""
    fast = catalog.fast_voice(language)
    main = catalog.get(narrator_id) or catalog.get(main_voice_id) or fast
    narrator = fast if (main and catalog.is_slow(main["id"]) and fast) else main
    genders = character_genders or {}
    merges = character_merges or {}
    ignored = character_ignored or set()
    stats = {"narrateur_rapide": bool(narrator is not main), "voix_personnages": 0}
    auto_assigned: dict[str, str] = {}
    distinct_fn = getattr(catalog, "distinct_voices", None)
    pref_engine = narrator.get("engine", "") if narrator else ""
    out: list[Segment] = []
    for seg, info in zip(segments, analyzed):
        seg_type = seg.meta.get("type") or info["type"]
        raw_sp = seg.meta.get("speaker") or info["speaker"]
        speaker = merges.get(raw_sp, raw_sp)
        if seg_type == "narration" or speaker == NARRATOR or not speaker:
            voice = narrator
            speaker = NARRATOR
            seg_type = "narration"
        elif speaker in ignored or speaker == "Inconnu":
            voice = narrator
            speaker = NARRATOR
            seg_type = "narration"
        else:
            chosen_id = character_voices.get(speaker, "")
            if not chosen_id:
                low = speaker.lower()
                chosen_id = next((v for k, v in character_voices.items() if k.lower() == low), "")
            chosen = catalog.get(chosen_id)
            if not chosen and designs and designs.get(speaker):
                chosen = _designed(catalog, book, speaker, designs[speaker])
            if chosen:
                voice = chosen
                stats["voix_personnages"] += 1
            else:
                key = speaker.lower()
                if key in auto_assigned:
                    voice = catalog.get(auto_assigned[key]) or narrator
                else:
                    g_val = genders.get(speaker) or seg.meta.get("gender") or info["gender"]
                    used = {v for v in (narrator["id"] if narrator else "",
                                        *character_voices.values(), *auto_assigned.values()) if v}
                    gender_id = male_id if g_val == "M" else female_id if g_val == "F" else ""
                    voice = None
                    if gender_id and gender_id not in used:
                        voice = catalog.get(gender_id)
                    if not voice and callable(distinct_fn):
                        pool = distinct_fn(language, g_val, preferred_engine=pref_engine, exclude_ids=used)
                        if pool:
                            voice = pool[len(auto_assigned) % len(pool)] if all(v["id"] in used for v in pool) else pool[0]
                    if not voice:
                        voice = catalog.get(gender_id) or narrator
                    if voice and catalog.is_slow(voice["id"]) and voice["id"] != gender_id:
                        voice = fast or voice           # automatic rule never picks the cloned voice
                    if voice:
                        auto_assigned[key] = voice["id"]
        meta = {**seg.meta, "type": seg_type, "speaker": speaker or NARRATOR,
                "emotion": seg.meta.get("emotion") or info["emotion"],
                "voice_id": voice["id"] if voice else "",
                "force_voice": bool(voice)}
        out.append(replace(seg, meta=meta))
    return out, stats


def _designed(catalog: VoiceCatalog, book: str, character: str, description: str) -> dict | None:
    """Kept for compatibility; described voices were removed with Qwen3-TTS."""
    return None


class LiveReadingPreparer(QThread):
    """Prepare live segments in the background, then emit :attr:`ready`."""

    ready = Signal(object, object)     # list[Segment], stats dict
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, segments: list[Segment], characters: set[str], catalog: VoiceCatalog,
                 main_voice_id: str, male_id: str, female_id: str,
                 character_voices: dict[str, str], language: str,
                 designs: dict[str, str] | None = None, book: str = "",
                 narrator_id: str = "",
                 character_genders: dict[str, str] | None = None,
                 character_merges: dict[str, str] | None = None,
                 character_ignored: set[str] | None = None) -> None:
        super().__init__()
        self._args = (segments, characters, catalog, main_voice_id, male_id, female_id,
                      character_voices, language)
        self._designs, self._book = designs or {}, book
        self._extra = (narrator_id, character_genders or {}, character_merges or {}, character_ignored or set())
        self._cancelled = False

    def cancel(self) -> None:
        """Ignore the result (the user pressed Stop)."""
        self._cancelled = True

    def run(self) -> None:
        segments, characters, catalog, main_id, male_id, female_id, choices, language = self._args
        try:
            self.status.emit("Analyse du texte…")
            analyzed = analyze_for_live_reading(segments, characters)
            self.status.emit("Attribution des voix…")
            narrator_id, genders, merges, ignored = self._extra
            live, stats = assign_voices(segments, analyzed, catalog, main_id, male_id, female_id,
                                        choices, language, self._designs, self._book,
                                        narrator_id=narrator_id, character_genders=genders,
                                        character_merges=merges, character_ignored=ignored)
            live = split_segments(live, CLONED_VOICE_SEGMENT_CHARS,
                                  lambda s: catalog.is_slow(s.meta.get("voice_id", "")))
            if not self._cancelled:
                self.ready.emit(live, stats)
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            log.exception("Préparation de la lecture vivante impossible")
            self.failed.emit(f"Préparation impossible : {exc}")
