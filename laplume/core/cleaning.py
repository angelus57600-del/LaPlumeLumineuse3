"""Turn raw extracted text into clean paragraphs, and tell which paragraphs
must never be read aloud (table of contents, copyright, chapter titles…).

Logic kept from v2 (version récente), unchanged in behaviour.
"""
from __future__ import annotations

import re
import unicodedata

# Parasitic lines removed during cleaning (page numbers, decorations).
SKIP_LINE = re.compile(r"^\s*(\d{1,4}|—\s*Page\s*\d+\s*—|[◆\-\*•\|═♦▸▶]{2,})\s*$", re.IGNORECASE)
# A line "ends a sentence" when it finishes with . ! ? … » "
PHRASE_END = re.compile(r'[.!?…»"”]\s*$')

RE_CHAPTER = re.compile(r"\bChapitre\s+\d+", re.IGNORECASE)
RE_PROLOGUE = re.compile(r"\b(Prologue|Épilogue|Appendice|Annexe|Sommaire|Index)\b", re.IGNORECASE)
RE_SENTENCE = re.compile(r"[.!?]")
RE_ROMAN = re.compile(r"^[IVXLCDM]+\.?\s*$")
RE_COPYRIGHT = re.compile(r"©|copyright|isbn|tous droits|édition", re.IGNORECASE)
RE_SUBTITLE = re.compile(r"^—\s*.+\s*—\s*$")
RE_ROMAN_SECTION = re.compile(r"^[IVXLCDM]+\.\s+\S", re.IGNORECASE)
RE_ARABIC_TITLE = re.compile(r"^\d{1,3}[\.,\-\s—]\s*\S")
_TITLE_LINE = re.compile(
    r"^(?:[IVXLCDM]+\.[ \t]|\d{1,3}[\.,][ \t]|Chapitre\s|Prologue|Épilogue"
    r"|CHAPITRE\s|PROLOGUE|ÉPILOGUE|—\s*.+\s*—\s*$)",
    re.IGNORECASE,
)


def is_table_of_contents(paragraph: str) -> bool:
    """True for a block listing several chapters (a table of contents)."""
    return paragraph.count("◆") >= 3 or len(RE_CHAPTER.findall(paragraph)) >= 2


def is_skippable(paragraph: str) -> bool:
    """True when this paragraph must NOT be read aloud."""
    if is_table_of_contents(paragraph) or RE_COPYRIGHT.search(paragraph):
        return True
    stripped = paragraph.strip()
    if RE_SUBTITLE.match(stripped):
        return True
    if RE_ROMAN_SECTION.match(stripped) and len(stripped) < 160:
        return True
    if RE_ARABIC_TITLE.match(stripped) and len(stripped) < 120 and not RE_SENTENCE.search(stripped[4:]):
        return True
    body = re.sub(r"^[IVXLCDM\d]+[\.\)]\s*", "", stripped, flags=re.IGNORECASE)
    if (RE_PROLOGUE.match(stripped) or RE_CHAPTER.match(stripped)) and len(stripped) < 160 \
            and not RE_SENTENCE.search(body):
        return True
    if len(stripped) < 120 and not RE_SENTENCE.search(stripped):
        # Short dialogue lines (— « ") are real text, keep them.
        if not (stripped.startswith(("—", "«", '"', "“")) and not RE_SUBTITLE.match(stripped)):
            return True
    return bool(RE_ROMAN.match(stripped))


def is_title_paragraph(paragraph: str) -> bool:
    """True for a short chapter/prologue title (used to build the chapter list)."""
    stripped = paragraph.strip()
    if is_table_of_contents(stripped) or len(stripped) >= 160:
        return False
    return bool(RE_CHAPTER.match(stripped) or RE_PROLOGUE.match(stripped)
                or RE_ROMAN_SECTION.match(stripped) or RE_SUBTITLE.match(stripped))


def clean_extracted_text(raw: str) -> str:
    """Repair hyphenation, drop parasitic lines and rebuild broken sentences.

    Paragraphs are separated by one blank line in the result.
    """
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"-\n(?=[a-zàâæçéèêëîïôœùûü])", "", raw)
    result: list[str] = []
    for block in re.split(r"\n{2,}", raw):
        lines = [ln.strip() for ln in block.splitlines()]
        lines = [ln for ln in lines if ln and not SKIP_LINE.match(ln)]
        if not lines:
            continue
        if any(ln.lower().startswith("#personnages") for ln in lines):
            result.append("\n".join(lines))
            continue
        separated: list[tuple[str, bool]] = []
        buffer: list[str] = []
        for line in lines:
            if _TITLE_LINE.match(line) and len(line) < 160 and not RE_SENTENCE.search(line[4:]):
                if buffer:
                    separated.append(("\n".join(buffer), False))
                    buffer = []
                separated.append((line, True))
            else:
                buffer.append(line)
        if buffer:
            separated.append(("\n".join(buffer), False))
        for content, is_title in separated:
            if is_title:
                if len(content) > 4:
                    result.append(content)
                continue
            result.extend(_join_lines(content))
    return "\n\n".join(result)


def _join_lines(content: str) -> list[str]:
    """Glue lines that do not end a sentence into one paragraph."""
    sub_lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    sentences: list[str] = []
    buf = ""
    for line in sub_lines:
        if not buf:
            buf = line
        elif line.startswith("[") or PHRASE_END.search(buf):
            sentences.append(buf)
            buf = line
        else:
            buf = f"{buf} {line}"
    if buf:
        sentences.append(buf)
    paragraph = re.sub(r" {2,}", " ", " ".join(sentences)).strip()
    return [paragraph] if len(paragraph) > 4 else []


def light_cleanup(text: str) -> str:
    """Final pass: collapse spaces and fix spaces before punctuation."""
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    for bad, good in ((" ,", ","), (" .", "."), (" !", "!"), (" ?", "?")):
        text = text.replace(bad, good)
    return text.strip()


def prepare_book_text(raw: str) -> str:
    """Full cleaning pipeline used when a book is opened."""
    return light_cleanup(clean_extracted_text(raw))


def sanitize_tts_text(text: str) -> str:
    """Normalise text before synthesis (combining marks, invisible characters)."""
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("\u0303", "")
    text = re.sub("[\u200b-\u200f\u202a-\u202e]", "", text)
    return re.sub(r"\s+", " ", text).strip()
