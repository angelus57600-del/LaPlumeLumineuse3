"""Book analysis: chapters, characters, emotions, summary, and the per-segment
narration analysis used by the live AI reading.

Correction 4: false characters are filtered (function words such as « dit »,
common nouns such as « nature », words that also appear in lower case in the
text, names without a capital letter) and a table of contents is never taken
as a chapter.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .cleaning import RE_CHAPTER, RE_PROLOGUE, is_skippable, is_table_of_contents, is_title_paragraph
from .segmentation import Segment, detect_dialogue_speaker, detect_speaker_gender, is_dialogue

NARRATOR = "Narrateur"

EMOTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "colère": ("colère", "hurla", "cria", "rage", "furieux", "gronda", "rugit", "éclata", "courroux",
               "fureur", "s'emporta", "tempêta", "tonna", "vociféra", "menaça", "frappa", "brisa",
               "claqua", "abattit", "arracha", "tais-toi", "assez", "imbécile"),
    "peur": ("peur", "trembla", "frisson", "angoisse", "effray", "terreur", "terrifi", "recula",
             "hésita", "pâlit", "tressaillit", "sursauta", "se figea", "glacé", "chair de poule",
             "souffle coupé", "pétrifi", "au secours", "fuyons"),
    "tristesse": ("triste", "pleura", "sanglot", "larme", "désespoir", "chagrin", "soupira",
                  "mélancolie", "deuil", "accablé", "solitude", "hélas", "désolé"),
    "joie": ("joie", "sourit", "heureux", "rayonn", "rire", "bonheur", "jubila", "exulta",
             "triompha", "célébra", "s'illumina", "radieux", "bravo", "trop bien", "génial", "super", "youpi"),
    "chuchotement": ("chuchota", "murmura", "souffla", "voix basse", "murmure", "susurra",
                     "à l'oreille", "tout bas"),
    "suspense": ("soudain", "brusquement", "tout à coup", "d'un seul coup", "dans l'obscurité",
                 "rôdait", "s'arrêta net", "retint son souffle", "le souffle coupé"),
}
# (speed multiplier, Edge pitch) per emotion — clearly audible while staying natural.
EMOTION_PROSODY: dict[str, tuple[float, str]] = {
    "colère": (1.12, "+12Hz"), "peur": (1.06, "+10Hz"), "tristesse": (0.86, "-12Hz"),
    "joie": (1.10, "+14Hz"), "chuchotement": (0.85, "-8Hz"), "suspense": (0.88, "-6Hz"),
}

# Words that can follow a speech verb or sit before « : » without being names.
NOT_CHARACTERS = {
    "le", "la", "les", "un", "une", "des", "du", "au", "aux", "ce", "cette", "ces", "il", "elle",
    "ils", "elles", "je", "tu", "nous", "vous", "on", "se", "son", "sa", "ses", "leur", "leurs",
    "mon", "ma", "mes", "ton", "ta", "tes", "mais", "donc", "car", "ni", "or", "et", "ou", "si",
    "alors", "après", "avant", "pendant", "plus", "très", "tout", "tous", "toute", "toutes",
    "même", "sans", "sous", "sur", "dans", "pour", "par", "vers", "entre", "depuis", "aussi",
    "encore", "bien", "trop", "peu", "déjà", "pas", "rien", "jamais", "dit", "répondit",
    "demanda", "souffla", "murmura", "cria", "hurla", "nature", "doucement", "simplement",
    "enfin", "puis", "ensuite", "lentement", "soudain", "narrateur", "interlocuteur",
    "chapitre", "prologue", "épilogue", "monsieur", "madame", "oui", "non", "voilà",
}
MIN_CHARACTER_LINES = 1


def detect_emotion(text: str) -> str:
    """First emotion whose keyword appears in *text*, or ''."""
    lowered = text.lower()
    for emotion, keywords in EMOTION_KEYWORDS.items():
        if any(k in lowered for k in keywords):
            return emotion
    return ""


@dataclass
class Chapter:
    """A chapter title and the character offset where it starts."""

    title: str
    offset: int


@dataclass
class BookAnalysis:
    """Result of :func:`analyze_book`."""

    title: str = "Livre"
    chapters: list[Chapter] = field(default_factory=list)
    characters: dict[str, dict] = field(default_factory=dict)
    summary: str = ""

    def chapter_at(self, offset: int) -> str:
        """Title of the chapter containing *offset* ('' before the first one)."""
        current = ""
        for chapter in self.chapters:
            if chapter.offset > offset:
                break
            current = chapter.title
        return current


def is_plausible_character(name: str, lowercase_words: Counter) -> bool:
    """Reject function words, common nouns and anything not capitalised."""
    name = name.strip()
    if not name or not name[0].isupper() or len(name) > 40:
        return False
    words = name.split()
    if len(words) > 2 or any(w.lower() in NOT_CHARACTERS for w in words):
        return False
    # A word that the book also uses in lower case is a common noun.
    return lowercase_words[words[0].lower()] < 2


def analyze_book(clean_text: str, characters_override: dict[str, dict] | None = None) -> BookAnalysis:
    """Chapters (never the table of contents), characters, summary."""
    paragraphs: list[tuple[str, int]] = []
    cursor = 0
    for para in clean_text.split("\n\n"):
        stripped = para.strip()
        if stripped:
            pos = clean_text.find(stripped, cursor)
            paragraphs.append((stripped, max(pos, 0)))
            cursor = max(pos, 0) + len(stripped)
    result = BookAnalysis()
    if not paragraphs:
        return result

    first = next((p for p, _ in paragraphs if not is_table_of_contents(p)), paragraphs[0][0])
    # A real title is short and is not a sentence; otherwise the file name is used.
    result.title = first if len(first) <= 70 and not re.search(r"[.!?…]$", first) else ""
    lowercase_words = Counter(re.findall(r"\b[a-zà-ÿ][a-zà-ÿ'\-]+\b", clean_text))

    counts: dict[str, dict] = {}
    for para, offset in paragraphs:
        if is_title_paragraph(para) and (RE_CHAPTER.search(para) or RE_PROLOGUE.search(para)):
            result.chapters.append(Chapter(para[:120], offset))
        speaker = detect_dialogue_speaker(para)
        if speaker:
            info = counts.setdefault(speaker, {"count": 0, "emotions": {}, "gender": ""})
            info["count"] += 1
            info["gender"] = info["gender"] or detect_speaker_gender(para)
            emotion = detect_emotion(para)
            if emotion:
                info["emotions"][emotion] = info["emotions"].get(emotion, 0) + 1
    if characters_override is not None:
        result.characters = dict(characters_override)
    else:
        result.characters = {k: v for k, v in counts.items() if v["count"] >= MIN_CHARACTER_LINES}

    readable = [p for p, _ in paragraphs if not is_skippable(p)]
    result.summary = " ".join(readable[:3])[:600]
    return result


def analyze_for_live_reading(segments: list[Segment], known_characters: set[str]) -> list[dict]:
    """Per-segment analysis for the live AI reading.

    Each item: {"type": "dialogue"|"narration", "speaker", "gender", "emotion"}.
    Only speakers present in *known_characters* (filtered list) are kept;
    everything else falls back cleanly to ``Narrateur``.
    """
    known_lower = {name.lower(): name for name in known_characters}
    analyzed: list[dict] = []
    for seg in segments:
        meta_type = seg.meta.get("type", "")
        raw_speaker = seg.meta.get("speaker") or seg.speaker
        if meta_type == "narration" or raw_speaker == NARRATOR:
            analyzed.append({
                "type": "narration",
                "speaker": NARRATOR,
                "gender": "",
                "emotion": detect_emotion(seg.text),
            })
            continue
        matched = known_lower.get(raw_speaker.lower(), "") if raw_speaker else ""
        dialogue = bool(matched) or (meta_type == "dialogue") or is_dialogue(seg.text)
        if dialogue and matched:
            analyzed.append({
                "type": "dialogue",
                "speaker": matched,
                "gender": seg.meta.get("gender") or detect_speaker_gender(seg.text),
                "emotion": detect_emotion(seg.text),
            })
        else:
            analyzed.append({
                "type": "narration",
                "speaker": NARRATOR,
                "gender": "",
                "emotion": detect_emotion(seg.text),
            })
    return analyzed
