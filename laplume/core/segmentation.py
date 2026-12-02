"""Cut clean text into natural reading segments.

Rules: at most 550 characters per segment, 280 for the cloned
voice; a short pause after paragraphs, questions and suspense.
"""
from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any

from .cleaning import is_skippable

MAX_SEGMENT_CHARS = 550
CLONED_VOICE_SEGMENT_CHARS = 280   # 180 cut sentences in two: extra pauses, broken intonation


@dataclass
class Segment:
    """One piece of text read in a single synthesis call.

    ``start``/``end`` are character offsets in the displayed text, used for
    highlighting and click-to-read. ``meta`` carries live-reading data
    (type, speaker, emotion, voice_id, force_voice).
    """

    text: str
    start: int
    end: int
    pause: float = 0.0
    speaker: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


# ── Dialogue speaker & gender ────────────────────────────────────────────────
_RE_COLON_SPEAKER = re.compile(
    r"^\s*(?!(?:Le|La|Les|L|Un|Une|Des|Du|Au|Ce|Cette|Ces|Il|Elle|Ils|Elles|Je|Tu|Nous"
    r"|Vous|On|Se|Son|Sa|Ses|Leur|Mon|Ma|Puis|Car|Mais|Et|Ou|Donc|Or|Ni|Plus|Tout|Tous"
    r"|Sans|Sur|Dans|Pour)\b)([A-ZÀ-Ý][\wÀ-ÿ]{1,17}(?:\s+[A-ZÀ-Ý][\wÀ-ÿ]{1,17})?)\s*:\s+(.+?)\s*$",
    re.UNICODE,
)
SPEECH_VERBS = (
    "dit|répondit|demanda|s'écria|cria|murmura|chuchota|souffla|gronda|hurla|reprit|ajouta"
    "|lança|déclara|s'exclama|continua|commença|soupira|articula|chanta|hésita|insista"
    "|trancha|répliqua|admit|avoua|supplia|ordonna|coupa|intervint"
)
# Case-sensitive on purpose: the name after the verb must start with a capital.
_RE_SAID = re.compile(r"\b(?:" + SPEECH_VERBS + r")\s+([A-ZÀ-Ý][a-zà-ÿ]{1,18})(?=[\s.,;!?\n]|$)")
_RE_MALE = re.compile(r"\b\w+[-–](?:t-)?(?:il|lui)\b", re.IGNORECASE)
_RE_FEMALE = re.compile(r"\b\w+[-–](?:t-)?(?:elle|elles)\b", re.IGNORECASE)
_VERBS_SHORT = r"(?:dit|répondit|hurla|cria|murmura|souffla|gronda|reprit|ajouta)"
_RE_HE = re.compile(r"\bil\s+" + _VERBS_SHORT + r"\b", re.IGNORECASE)
_RE_SHE = re.compile(r"\belle\s+" + _VERBS_SHORT + r"\b", re.IGNORECASE)
DIALOGUE_STARTS = ("—", "–", "«", '"', "“")


def detect_dialogue_speaker(text: str) -> str:
    """Return the speaker of a dialogue paragraph, or '' when unknown.

    Handles « Aldric : texte » and « — texte, dit Harbour. ».
    """
    t = text.strip()
    match = _RE_COLON_SPEAKER.match(t)
    if match:
        return match.group(1).strip()
    if t.startswith(DIALOGUE_STARTS):
        said = _RE_SAID.search(t)
        if said:
            return said.group(1)
    return ""


def detect_speaker_gender(text: str) -> str:
    """'M', 'F' or '' from French inversions (dit-il, répondit-elle…)."""
    if _RE_MALE.search(text) or _RE_HE.search(text):
        return "M"
    if _RE_FEMALE.search(text) or _RE_SHE.search(text):
        return "F"
    return ""


def is_dialogue(text: str) -> bool:
    """True when the segment is a line of dialogue."""
    return text.lstrip().startswith(DIALOGUE_STARTS) or bool(_RE_COLON_SPEAKER.match(text))


# ── Sentence grouping ────────────────────────────────────────────────────────
def end_pause(text: str, is_paragraph_end: bool) -> float:
    """Natural pause (seconds) after a piece of text."""
    t = text.rstrip()
    if is_paragraph_end:
        return 0.45
    if t.endswith(("…", "...")):
        return 0.25
    if t.endswith(("!", "?")):
        return 0.18
    return 0.0


def group_sentences(text: str, max_chars: int) -> list[str]:
    """Group the sentences of a long paragraph into blocks of ≤ max_chars."""
    splits = list(re.finditer(r"(?<=[.!?…])\s+(?=\S)", text))
    if not splits:
        return [text]
    groups: list[str] = []
    start = cur_end = 0
    for match in splits:
        if match.start() - start > max_chars and cur_end > start:
            groups.append(text[start:cur_end].strip())
            start = cur_end + 1
        cur_end = match.start()
    groups.append(text[start:].strip())
    return [g for g in groups if g]


def force_wrap(text: str, max_chars: int) -> list[str]:
    """Split on word boundaries when a sentence alone is too long."""
    words = text.split()
    if not words:
        return [text] if text else []
    chunks, current = [], words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= max_chars:
            current = f"{current} {word}"
        else:
            chunks.append(current)
            current = word
    chunks.append(current)
    return chunks


def split_for_engine(text: str, max_chars: int) -> list[str]:
    """Split text into pieces ≤ max_chars: sentences, then , ; : then words."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    result: list[str] = []
    for chunk in group_sentences(text, max_chars):
        if len(chunk) <= max_chars:
            result.append(chunk)
            continue
        buf = ""
        for part in re.split(r"(?<=[,;:])\s+", chunk):
            candidate = f"{buf} {part}".strip()
            if len(candidate) <= max_chars:
                buf = candidate
                continue
            if buf:
                result.append(buf)
            if len(part) <= max_chars:
                buf = part
            else:
                result.extend(force_wrap(part, max_chars))
                buf = ""
        if buf:
            result.append(buf)
    return result


# ── Segments ─────────────────────────────────────────────────────────────────
def make_segments(clean_text: str, max_chars: int = MAX_SEGMENT_CHARS) -> list[Segment]:
    """Cut the cleaned book into segments, skipping non-readable paragraphs."""
    segments: list[Segment] = []
    cursor = 0
    for paragraph in clean_text.split("\n\n"):
        para = paragraph.strip()
        if not para:
            cursor += 2
            continue
        start = clean_text.find(para, cursor)
        start = cursor if start < 0 else start
        cursor = start + len(para) + 2
        if is_skippable(para):
            continue
        speaker = detect_dialogue_speaker(para)
        if len(para) <= max_chars:
            segments.append(Segment(para, start, start + len(para), end_pause(para, True), speaker))
            continue
        groups = group_sentences(para, max_chars)
        offset = start
        for index, group in enumerate(groups):
            pos = clean_text.find(group, offset)
            offset = offset if pos < 0 else pos
            last = index == len(groups) - 1
            segments.append(Segment(group, offset, offset + len(group), end_pause(group, last),
                                    detect_dialogue_speaker(group) or speaker))
            offset += len(group)
    return segments


def split_segments(segments: list[Segment], max_chars: int, predicate=lambda s: True) -> list[Segment]:
    """Re-split long segments (e.g. 180 characters for the cloned voice).

    Only segments for which *predicate* returns True are split; the pause
    stays on the last piece.
    """
    out: list[Segment] = []
    for seg in segments:
        if len(seg.text) <= max_chars or not predicate(seg):
            out.append(seg)
            continue
        pieces = split_for_engine(seg.text, max_chars)
        offset = seg.start
        for index, piece in enumerate(pieces):
            pos = seg.text.find(piece, max(0, offset - seg.start))
            begin = seg.start + pos if pos >= 0 else offset
            last = index == len(pieces) - 1
            out.append(Segment(piece, begin, begin + len(piece), seg.pause if last else 0.0,
                               seg.speaker, dict(seg.meta)))
            offset = begin + len(piece)
    return out


def segment_at(segments: list[Segment], char_pos: int) -> int:
    """Index of the segment containing *char_pos* (or the next one), -1 if none."""
    if not segments:
        return -1
    starts = [s.start for s in segments]
    index = bisect.bisect_right(starts, char_pos) - 1
    if index >= 0 and segments[index].start <= char_pos <= segments[index].end:
        return index
    return min(max(index + 1, 0), len(segments) - 1)
