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
NARRATOR = "Narrateur"

# Strict "Nom : Dialogue" format at start of line/paragraph:
# - case-insensitive, handles accents, hyphens, apostrophes, and compound names (up to 3 words)
# - optional whitespace before and/or after ':'
_NAME_PART = r"[^\W\d_]+(?:['’‐‑-][^\W\d_]+)*"
_RE_COLON_SPEAKER = re.compile(
    rf"^({_NAME_PART}(?:[^\S\r\n]+{_NAME_PART}){{0,2}})[^\S\r\n]*:[^\S\r\n]*(.+)$"
)
COLON_FORBIDDEN_WORDS = {
    "le", "la", "les", "l", "un", "une", "des", "du", "au", "aux", "ce", "cette", "ces",
    "il", "elle", "ils", "elles", "je", "tu", "nous", "vous", "on", "se", "son", "sa", "ses",
    "leur", "leurs", "mon", "ma", "mes", "ton", "ta", "tes", "mais", "donc", "car", "ni",
    "or", "et", "ou", "si", "alors", "après", "avant", "pendant", "plus", "très", "tout",
    "tous", "toute", "toutes", "même", "sans", "sous", "sur", "dans", "pour", "par", "vers",
    "entre", "depuis", "aussi", "encore", "bien", "trop", "peu", "déjà", "pas", "rien",
    "jamais", "puis", "ensuite", "enfin", "soudain", "chapitre", "prologue", "épilogue",
    "note", "attention", "remarque", "exemple", "avertissement", "rappel", "conseil",
    "source", "titre", "auteur", "date", "lieu", "scène", "acte", "partie", "tome", "volume",
    "http", "https", "ftp", "mailto",
}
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


def _normalize_speaker_name(raw_name: str) -> str:
    """Normalize a speaker name while preserving intentional mixed casing."""
    cleaned = re.sub(r"\s+", " ", raw_name.strip())
    cleaned = cleaned.translate(str.maketrans("’‐‑", "'--"))
    if cleaned.lower() in ("narrateur", "narratrice"):
        return NARRATOR
    if cleaned.islower() or cleaned.isupper():
        return cleaned.title()
    return cleaned


def parse_colon_dialogue(text: str) -> tuple[str, str] | None:
    """Parse a strict ``Nom : Dialogue`` line and return ``(speaker, dialogue)`` or None.

    Accepts optional spaces around ``:``, is case-insensitive, and supports
    accents, hyphens, apostrophes, and compound names. Never matches URLs or
    common French function words / structural labels.
    """
    t = (text or "").strip()
    match = _RE_COLON_SPEAKER.match(t)
    if not match:
        return None
    raw_name = re.sub(r"\s+", " ", match.group(1).strip())
    dialogue = match.group(2).strip()
    if not raw_name or not dialogue or len(raw_name) > 40 or dialogue.startswith("//"):
        return None
    words = raw_name.split()
    if len(words) > 3:
        return None
    if words[0].lower() in COLON_FORBIDDEN_WORDS:
        return None
    if len(words) > 1 and all(w.lower() in COLON_FORBIDDEN_WORDS for w in words):
        return None
    return _normalize_speaker_name(raw_name), dialogue


def strip_speaker_prefix(text: str) -> str:
    """Remove a leading ``Nom :`` prefix so the speaker name is never read aloud."""
    parsed = parse_colon_dialogue(text)
    return parsed[1] if parsed else text


def detect_dialogue_speaker(text: str) -> str:
    """Return the speaker of a strict ``Nom : Dialogue`` line, or '' for narration."""
    parsed = parse_colon_dialogue(text)
    if parsed and parsed[0] != NARRATOR:
        return parsed[0]
    return ""


def detect_speaker_gender(text: str) -> str:
    """'M', 'F' or '' from French inversions (dit-il, répondit-elle…)."""
    if _RE_MALE.search(text) or _RE_HE.search(text):
        return "M"
    if _RE_FEMALE.search(text) or _RE_SHE.search(text):
        return "F"
    return ""


def is_dialogue(text: str) -> bool:
    """True only when the text is a strict ``Nom : Dialogue`` character line."""
    return bool(detect_dialogue_speaker(text))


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
    for paragraph in clean_text.splitlines():
        para = paragraph.strip()
        if not para:
            cursor += 1
            continue
        start = clean_text.find(para, cursor)
        start = cursor if start < 0 else start
        cursor = start + len(para) + 1
        if is_skippable(para):
            continue
        parsed = parse_colon_dialogue(para)
        if parsed:
            speaker, spoken = parsed
            seg_type = "narration" if speaker == NARRATOR else "dialogue"
            spoken_start = start + len(para) - len(spoken)
        else:
            speaker, spoken, seg_type = NARRATOR, para, "narration"
            spoken_start = start
        meta = {"type": seg_type, "speaker": speaker, "prefix_processed": True}
        if len(spoken) <= max_chars:
            segments.append(Segment(spoken, spoken_start, spoken_start + len(spoken),
                                    end_pause(spoken, True), speaker, dict(meta)))
            continue
        groups = group_sentences(spoken, max_chars)
        offset = spoken_start
        for index, group in enumerate(groups):
            pos = clean_text.find(group, offset)
            offset = offset if pos < 0 else pos
            last = index == len(groups) - 1
            segments.append(Segment(group, offset, offset + len(group), end_pause(group, last),
                                    speaker, dict(meta)))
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
