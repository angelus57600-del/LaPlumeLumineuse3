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
                  designs: dict[str, str] | None = None, book: str = "") -> tuple[list[Segment], dict]:
    """Return copies of *segments* with a forced voice and emotion in ``meta``.

    - narration: main voice, or a fast voice when the main voice is cloned;
    - dialogue: the character's chosen voice, else male/female voice, else the
      main voice — but never the cloned voice unless it was chosen explicitly.
    """
    fast = catalog.fast_voice(language)
    main = catalog.get(main_voice_id) or fast
    narrator = fast if (main and catalog.is_slow(main["id"]) and fast) else main
    stats = {"narrateur_rapide": bool(narrator is not main), "voix_personnages": 0}
    out: list[Segment] = []
    for seg, info in zip(segments, analyzed):
        if info["type"] == "narration":
            voice = narrator
        else:
            chosen = catalog.get(character_voices.get(info["speaker"], ""))
            if not chosen and designs and designs.get(info["speaker"]):
                chosen = _designed(catalog, book, info["speaker"], designs[info["speaker"]])
            if chosen:
                voice = chosen
                stats["voix_personnages"] += 1
            else:
                gender_id = male_id if info["gender"] == "M" else female_id if info["gender"] == "F" else ""
                voice = catalog.get(gender_id) or main
                if voice and catalog.is_slow(voice["id"]) and voice["id"] != gender_id:
                    voice = fast or voice           # automatic rule never picks the cloned voice
        meta = {**seg.meta, "type": info["type"], "speaker": info["speaker"] or NARRATOR,
                "emotion": info["emotion"], "voice_id": voice["id"] if voice else "",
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
                 designs: dict[str, str] | None = None, book: str = "") -> None:
        super().__init__()
        self._args = (segments, characters, catalog, main_voice_id, male_id, female_id,
                      character_voices, language)
        self._designs, self._book = designs or {}, book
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
            live, stats = assign_voices(segments, analyzed, catalog, main_id, male_id, female_id,
                                        choices, language, self._designs, self._book)
            live = split_segments(live, CLONED_VOICE_SEGMENT_CHARS,
                                  lambda s: catalog.is_slow(s.meta.get("voice_id", "")))
            if not self._cancelled:
                self.ready.emit(live, stats)
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            log.exception("Préparation de la lecture vivante impossible")
            self.failed.emit(f"Préparation impossible : {exc}")
