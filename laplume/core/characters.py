"""Character detection and dialogue attribution (tagged mode & automatic mode).

Two modes chosen automatically when opening a book:
- Tagged mode: the file contains ``#personnages`` or ``[Nom]`` tags.
- Automatic mode: rules a -> b -> c -> d -> e, name validation, variant
  merging ("le capitaine Personnage A" -> "Personnage A"), and gender deduction.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from .cleaning import is_skippable
from .segmentation import (
    DIALOGUE_STARTS, MAX_SEGMENT_CHARS, SPEECH_VERBS, Segment, detect_speaker_gender, end_pause,
    group_sentences, is_dialogue,
)

NARRATOR = "Narrateur"
UNKNOWN_SPEAKER = "Inconnu"
MIN_CHARACTER_LINES = 2

_TAG_LINE_RE = re.compile(r"^\s*\[([^\]|]+?)(?:\|([^\]]+))?\]\s*(.*)$")
_HEADER_START_RE = re.compile(r"^\s*#personnages\s*$", re.IGNORECASE | re.MULTILINE)
_HEADER_BLOCK_RE = re.compile(r"(?is)^\s*#personnages\b.*?\n#fin\s*(?:\n|$)")
_QUOTED_SPLIT_RE = re.compile(r"(«[^»]+»|\"[^\"]+\"|“[^”]+”)")
_DASH_INCISE_RE = re.compile(
    r"^([—–]\s*.+?),\s*((?:" + SPEECH_VERBS + r")\b.+)$", re.IGNORECASE
)
_SAID_VARIANT_RE = re.compile(
    r"\b(?:" + SPEECH_VERBS + r")\s+"
    r"(?:(?:le|la|l')\s+)?(?:capitaine|commandant|général|colonel|lieutenant|sergent|docteur|professeur|"
    r"maître|seigneur|roi|reine|prince|princesse|inspecteur|commissaire|père|mère|frère|sœur|"
    r"monsieur|madame|mademoiselle|M\.|Mr|Mme|Mlle)?\s*"
    r"([A-ZÀ-Ý][a-zà-ÿA-ZÀ-Ý'\-]*(?:\s+[A-ZÀ-Ý][a-zà-ÿA-ZÀ-Ý'\-]*){0,2})(?=[\s.,;!?\n]|$)"
)
_COLON_SPEAKER_RE = re.compile(
    r"^\s*([A-ZÀ-Ý][\wÀ-ÿ'\-]*(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'\-]*){0,2})\s*:\s+(.+?)\s*$"
)
_TITLE_PREFIX_RE = re.compile(
    r"^(?:(?:le|la|l')\s+)?(?:capitaine|commandant|général|colonel|lieutenant|sergent|docteur|dr|"
    r"professeur|maître|seigneur|roi|reine|prince|princesse|inspecteur|commissaire|"
    r"monsieur|madame|mademoiselle|m\.|mr|mme|mlle)\s+",
    re.IGNORECASE,
)

TAG_EMOTION_MAP = {
    "neutre": "",
    "joie": "joie",
    "tristesse": "tristesse",
    "colère": "colère",
    "peur": "peur",
    "surprise": "suspense",
    "murmure": "chuchotement",
    "cri": "colère",
}

FORBIDDEN_NAMES = {
    "le", "la", "les", "un", "une", "des", "du", "au", "aux", "ce", "cette", "ces", "il", "elle",
    "ils", "elles", "je", "tu", "nous", "vous", "on", "se", "son", "sa", "ses", "leur", "leurs",
    "mon", "ma", "mes", "ton", "ta", "tes", "mais", "donc", "car", "ni", "or", "et", "ou", "si",
    "alors", "après", "avant", "pendant", "plus", "très", "tout", "tous", "toute", "toutes",
    "même", "sans", "sous", "sur", "dans", "pour", "par", "vers", "entre", "depuis", "aussi",
    "encore", "bien", "trop", "peu", "déjà", "pas", "rien", "jamais", "dit", "répondit",
    "demanda", "souffla", "murmura", "cria", "hurla", "ajouta", "reprit", "lança", "déclara",
    "continua", "commença", "soupira", "articula", "chanta", "hésita", "insista", "trancha",
    "répliqua", "admit", "avoua", "supplia", "ordonna", "coupa", "intervint", "chuchota",
    "nature", "doucement", "simplement", "enfin", "puis", "ensuite", "lentement", "soudain",
    "narrateur", "narratrice", "interlocuteur", "inconnu", "chapitre", "prologue", "épilogue",
    "monsieur", "madame", "mademoiselle", "oui", "non", "voilà",
    "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche",
    "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
    "octobre", "novembre", "décembre",
}


@dataclass
class CharacterProfile:
    """Detected or declared character metadata."""

    name: str
    gender: str = "inconnu"         # homme | femme | inconnu
    count: int = 0
    aliases: list[str] = field(default_factory=list)
    voice_description: str = ""
    emotions: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "count": self.count,
            "gender": {"homme": "M", "femme": "F"}.get(self.gender, ""),
            "gender_label": self.gender,
            "aliases": list(self.aliases),
            "voice_description": self.voice_description,
            "emotions": dict(self.emotions),
        }


@dataclass
class ParsedBookContent:
    """Clean display text + segments with speaker/emotion metadata + character map."""

    display_text: str
    segments: list[Segment]
    characters: dict[str, dict]
    mode: str = "auto"              # "tagged" | "auto"
    narrator_gender: str = "inconnu"


def is_tagged_text(text: str) -> bool:
    """True when the book uses ``#personnages`` or ``[Nom]`` dialogue tags."""
    if _HEADER_START_RE.search(text):
        return True
    return any(_TAG_LINE_RE.match(p.strip()) for p in text.split("\n\n") if p.strip())


def _canonical_base(name: str) -> str:
    stripped = _TITLE_PREFIX_RE.sub("", name.strip()).strip()
    return stripped or name.strip()


def _normalize_gender(raw: str) -> str:
    val = raw.strip().lower()
    if val in ("homme", "m", "masculin"):
        return "homme"
    if val in ("femme", "f", "féminin", "feminin"):
        return "femme"
    return "inconnu"


def _is_valid_name(name: str, lowercase_words: Counter) -> bool:
    name = name.strip()
    if not name or not name[0].isupper() or len(name) > 40:
        return False
    words = name.split()
    if len(words) > 3:
        return False
    if any(w.lower().strip(".,;!?") in FORBIDDEN_NAMES for w in words):
        return False
    return lowercase_words[words[0].lower()] < 2


def _parse_header(raw_text: str) -> tuple[str, dict[str, CharacterProfile], dict[str, str], str]:
    """Extract ``#personnages ... #fin`` block and return (body_text, profiles, alias_map, narrator_gender)."""
    profiles: dict[str, CharacterProfile] = {}
    aliases: dict[str, str] = {}
    narrator_gender = "inconnu"

    match = _HEADER_BLOCK_RE.match(raw_text)
    if not match:
        return raw_text, profiles, aliases, narrator_gender

    block = match.group(0)
    body = raw_text[match.end():].lstrip("\n")
    for line in block.splitlines()[1:]:
        line = line.strip()
        if not line or line.lower().startswith("#fin"):
            continue
        if "=" not in line:
            continue
        left, right = line.split("=", 1)
        name = left.strip()
        alias_part = ""
        if "|" in right:
            right, alias_section = right.split("|", 1)
            if ":" in alias_section:
                alias_part = alias_section.split(":", 1)[1]
        parts = [p.strip() for p in right.split(",", 1)]
        gender = _normalize_gender(parts[0]) if parts else "inconnu"
        desc = parts[1] if len(parts) > 1 else ""
        if name.lower() in ("narrateur", "narratrice"):
            narrator_gender = gender
            continue
        alias_list = [a.strip() for a in alias_part.split(",") if a.strip()] if alias_part else []
        profiles[name] = CharacterProfile(name=name, gender=gender, voice_description=desc, aliases=alias_list)
        aliases[name.lower()] = name
        for al in alias_list:
            aliases[al.lower()] = name
    return body, profiles, aliases, narrator_gender


def _split_tagged_paragraph(para: str) -> list[tuple[str, bool]]:
    """Split a tagged paragraph into [(piece, is_character_speech), ...].

    Text inside « » (or quotes) is spoken by the character; incises outside are
    spoken by the narrator. For dash-started lines without quotes, any trailing
    speech-verb incise after a comma is given to the narrator.
    """
    pieces: list[tuple[str, bool]] = []
    if _QUOTED_SPLIT_RE.search(para):
        pos = 0
        for m in _QUOTED_SPLIT_RE.finditer(para):
            before = para[pos:m.start()].strip()
            if before:
                pieces.append((before, False))
            pieces.append((m.group(0).strip(), True))
            pos = m.end()
        after = para[pos:].strip()
        if after:
            pieces.append((after, False))
        return pieces

    dash_match = _DASH_INCISE_RE.match(para.strip())
    if dash_match:
        return [(dash_match.group(1).strip(), True), (dash_match.group(2).strip(), False)]
    return [(para.strip(), True)]


def _parse_tagged(raw_text: str, emotion_fn) -> ParsedBookContent:
    body, profiles, aliases, narrator_gender = _parse_header(raw_text)
    clean_paras: list[str] = []
    tagged_entries: list[tuple[str, str, str]] = []   # (clean_para, speaker, emotion)

    for raw_para in body.split("\n\n"):
        para = raw_para.strip()
        if not para:
            continue
        tag_m = _TAG_LINE_RE.match(para)
        if tag_m:
            raw_name, raw_emo, rest = tag_m.group(1).strip(), (tag_m.group(2) or "").strip().lower(), tag_m.group(3).strip()
            speaker = aliases.get(raw_name.lower(), raw_name)
            if speaker not in profiles:
                profiles[speaker] = CharacterProfile(name=speaker)
            emotion = TAG_EMOTION_MAP.get(raw_emo, raw_emo)
            if rest:
                clean_paras.append(rest)
                tagged_entries.append((rest, speaker, emotion))
        else:
            clean_paras.append(para)
            tagged_entries.append((para, NARRATOR, ""))

    display_text = "\n\n".join(clean_paras)
    segments: list[Segment] = []
    cursor = 0
    for para, speaker, emotion in tagged_entries:
        start = display_text.find(para, cursor)
        start = cursor if start < 0 else start
        cursor = start + len(para) + 2
        if is_skippable(para):
            continue
        if speaker == NARRATOR:
            for idx, group in enumerate(group_sentences(para, MAX_SEGMENT_CHARS) if len(para) > MAX_SEGMENT_CHARS else [para]):
                pos = display_text.find(group, start)
                pos = start if pos < 0 else pos
                last = (idx == 0) if len(para) <= MAX_SEGMENT_CHARS else (pos + len(group) >= start + len(para))
                segments.append(Segment(
                    group, pos, pos + len(group), end_pause(group, last), NARRATOR,
                    {"type": "narration", "speaker": NARRATOR, "emotion": emotion or emotion_fn(group),
                     "force_voice": True},
                ))
            continue

        profiles[speaker].count += 1
        emo = emotion or emotion_fn(para)
        if emo:
            profiles[speaker].emotions[emo] = profiles[speaker].emotions.get(emo, 0) + 1
        parts = _split_tagged_paragraph(para)
        search_from = start
        for idx, (piece, is_char) in enumerate(parts):
            pos = display_text.find(piece, search_from)
            pos = search_from if pos < 0 else pos
            search_from = pos + len(piece)
            last = idx == len(parts) - 1
            seg_speaker = speaker if is_char else NARRATOR
            seg_type = "dialogue" if is_char else "narration"
            segments.append(Segment(
                piece, pos, pos + len(piece), end_pause(piece, last), seg_speaker,
                {"type": seg_type, "speaker": seg_speaker, "emotion": emo if is_char else "",
                 "force_voice": True},
            ))

    chars = {name: prof.to_dict() for name, prof in profiles.items() if prof.count > 0}
    return ParsedBookContent(display_text, segments, chars, mode="tagged", narrator_gender=narrator_gender)


def _has_dialogue_marker(text: str) -> bool:
    t = text.strip()
    return t.startswith(DIALOGUE_STARTS) or bool(_QUOTED_SPLIT_RE.search(t)) or " — " in t or " – " in t


def _extract_raw_speaker(para: str, lowercase_words: Counter) -> tuple[str, str]:
    """Apply rules (a) and (b) to return (raw_name, rule) or ('', '')."""
    t = para.strip()
    m_col = _COLON_SPEAKER_RE.match(t)
    if m_col:
        cand = m_col.group(1).strip()
        if _is_valid_name(cand, lowercase_words):
            return cand, "a"
    if _has_dialogue_marker(t):
        m_said = _SAID_VARIANT_RE.search(t)
        if m_said:
            cand = m_said.group(1).strip()
            if _is_valid_name(cand, lowercase_words):
                return cand, "b"
    return "", ""


_MALE_TITLE_RE = re.compile(
    r"\b(?:le\s+capitaine|le\s+commandant|le\s+roi|le\s+prince|le\s+seigneur|monsieur|m\.|mr|père|frère)\b",
    re.IGNORECASE,
)
_FEMALE_TITLE_RE = re.compile(
    r"\b(?:la\s+reine|la\s+princesse|la\s+capitaine|madame|mademoiselle|mme|mlle|mère|sœur)\b",
    re.IGNORECASE,
)
_MALE_PRONOUN_RE = re.compile(r"\b(?:il|lui-même)\b", re.IGNORECASE)
_FEMALE_PRONOUN_RE = re.compile(r"\b(?:elle|elle-même)\b", re.IGNORECASE)


def _infer_gender_from_story(name: str, aliases: list[str], paragraphs: list[tuple[str, int]]) -> str:
    """Deduce character gender ('homme', 'femme', 'inconnu') from titles and nearby pronouns."""
    male = female = 0
    variants = [name, *aliases]
    for v in variants:
        if _MALE_TITLE_RE.search(v):
            male += 2
        if _FEMALE_TITLE_RE.search(v):
            female += 2
    name_pat = re.compile(r"\b(?:" + "|".join(re.escape(v) for v in variants) + r")\b")
    for para, _ in paragraphs:
        if _COLON_SPEAKER_RE.match(para):
            continue
        for m in name_pat.finditer(para):
            before = para[max(0, m.start() - 25):m.start()]
            after = para[m.end():min(len(para), m.end() + 140)]
            if _MALE_TITLE_RE.search(before):
                male += 2
            if _FEMALE_TITLE_RE.search(before):
                female += 2
            male += len(_MALE_PRONOUN_RE.findall(after))
            female += len(_FEMALE_PRONOUN_RE.findall(after))
    if male > female:
        return "homme"
    if female > male:
        return "femme"
    return "inconnu"


_INLINE_DASH_RE = re.compile(r"\s+(?=[—–]\s+\S)")
_LEADING_SUBJECT_RE = re.compile(r"^\s*([A-ZÀ-Ý][a-zà-ÿ'\-]{2,20})\b")


def _split_mixed_paragraph(para: str) -> list[tuple[str, bool]]:
    """Split a paragraph into [(piece, is_dialogue_part), ...] without changing display text."""
    t = para.strip()
    if t.startswith(DIALOGUE_STARTS) or _COLON_SPEAKER_RE.match(t):
        return [(t, True)]
    parts = [p.strip() for p in _INLINE_DASH_RE.split(t) if p.strip()]
    if len(parts) <= 1:
        return [(t, is_dialogue(t))]
    out: list[tuple[str, bool]] = []
    for p in parts:
        out.append((p, p.startswith(("—", "–"))))
    return out


def _subject_from_narration(narration: str, lowercase_words: Counter) -> str:
    """Best-effort character name from the narration immediately preceding an inline '—'."""
    m = _LEADING_SUBJECT_RE.match(narration)
    if m and _is_valid_name(m.group(1), lowercase_words):
        return m.group(1)
    # Also check possessive/genitive like "la voix d'Harbour" or "vers Saviour"
    for m2 in re.finditer(r"\b(?:d'|de\s+|vers\s+)([A-ZÀ-Ý][a-zà-ÿ'\-]{2,20})\b", narration):
        if _is_valid_name(m2.group(1), lowercase_words):
            return m2.group(1)
    return ""


def _parse_automatic(clean_text: str, emotion_fn) -> ParsedBookContent:
    lowercase_words = Counter(re.findall(r"\b[a-zà-ÿ][a-zà-ÿ'\-]+\b", clean_text))
    paragraphs: list[tuple[str, int]] = []
    cursor = 0
    for raw_para in clean_text.split("\n\n"):
        para = raw_para.strip()
        if not para:
            cursor += 2
            continue
        start = clean_text.find(para, cursor)
        start = cursor if start < 0 else start
        cursor = start + len(para) + 2
        paragraphs.append((para, start))

    # Build sub-units [(para_idx, piece_text, start_offset, is_dialogue, narration_ctx)]
    units: list[tuple[int, str, int, bool, str]] = []
    for idx, (para, start) in enumerate(paragraphs):
        if is_skippable(para):
            continue
        pieces = _split_mixed_paragraph(para)
        search_from = start
        prev_narr = ""
        for piece, is_dlg in pieces:
            pos = clean_text.find(piece, search_from)
            pos = search_from if pos < 0 else pos
            search_from = pos + len(piece)
            units.append((idx, piece, pos, is_dlg, prev_narr if is_dlg else ""))
            prev_narr = piece if not is_dlg else ""

    # First pass: collect candidate names (rules a, b, and narration subject before inline '—')
    raw_hits: list[tuple[int, str, str]] = []
    base_names: set[str] = set()
    for u_idx, (_, piece, _, is_dlg, narr_ctx) in enumerate(units):
        if not is_dlg:
            continue
        raw_name, rule = _extract_raw_speaker(piece, lowercase_words)
        if not raw_name and narr_ctx:
            subj = _subject_from_narration(narr_ctx, lowercase_words)
            if subj:
                raw_name, rule = subj, "b"
        if raw_name:
            raw_hits.append((u_idx, raw_name, rule))
            base = _canonical_base(raw_name)
            if base == raw_name:
                base_names.add(base)

    alias_to_canon: dict[str, str] = {}
    for _, raw_name, _ in raw_hits:
        base = _canonical_base(raw_name)
        canon = base if (base in base_names or base != raw_name) else raw_name
        alias_to_canon[raw_name] = canon

    profiles: dict[str, CharacterProfile] = {}
    hit_by_idx = {u_idx: alias_to_canon[raw_name] for u_idx, raw_name, _ in raw_hits}

    # Count explicit lines & deduce gender from surrounding text
    for u_idx, canon in hit_by_idx.items():
        piece = units[u_idx][1]
        prof = profiles.setdefault(canon, CharacterProfile(name=canon))
        prof.count += 1
        raw_name = next(r for i, r, _ in raw_hits if i == u_idx)
        if raw_name != canon and raw_name not in prof.aliases:
            prof.aliases.append(raw_name)
        g = detect_speaker_gender(piece)
        if g == "M":
            prof.gender = "homme"
        elif g == "F":
            prof.gender = "femme"

    for prof in profiles.values():
        if prof.gender == "inconnu":
            prof.gender = _infer_gender_from_story(prof.name, prof.aliases, paragraphs)

    # Second pass: resolve rules c (pronoun in last 3 paragraphs), d (alternation), e (Inconnu)
    segments: list[Segment] = []
    recent_by_gender: list[tuple[int, str, str]] = []   # (para_idx, canon, gender)
    last_two_speakers: list[str] = []

    for u_idx, (idx, para, start, dialogue, narr_ctx) in enumerate(units):
        speaker = NARRATOR
        seg_gender = ""

        if dialogue:
            if u_idx in hit_by_idx:
                speaker = hit_by_idx[u_idx]
                seg_gender = {"homme": "M", "femme": "F"}.get(profiles[speaker].gender, "")
            else:
                g = detect_speaker_gender(para) or detect_speaker_gender(narr_ctx)
                if not g and narr_ctx:
                    if re.match(r"^\s*Il\b", narr_ctx):
                        g = "M"
                    elif re.match(r"^\s*Elle\b", narr_ctx):
                        g = "F"
                if g:
                    # Rule c: last named character of this gender in the 3 preceding paragraphs
                    target_g = "homme" if g == "M" else "femme"
                    match_c = next(
                        (sp for p_i, sp, sp_g in reversed(recent_by_gender)
                         if idx - p_i <= 3 and sp_g == target_g),
                        "",
                    )
                    if not match_c:
                        for p_i in range(u_idx - 1, max(-1, u_idx - 6), -1):
                            cand = hit_by_idx.get(p_i, "")
                            if cand and profiles[cand].gender == "inconnu":
                                profiles[cand].gender = target_g
                                recent_by_gender.append((units[p_i][0], cand, target_g))
                                match_c = cand
                                break
                    speaker = match_c or UNKNOWN_SPEAKER
                    seg_gender = g
                    if match_c:
                        profiles[match_c].count += 1
                elif len(last_two_speakers) >= 2:
                    # Rule d: two-person exchange without incise -> alternate
                    speaker = last_two_speakers[-2]
                    seg_gender = {"homme": "M", "femme": "F"}.get(profiles[speaker].gender, "")
                    profiles[speaker].count += 1
                else:
                    # Rule e: Inconnu (default voice)
                    speaker = UNKNOWN_SPEAKER

            if speaker not in (NARRATOR, UNKNOWN_SPEAKER):
                g_label = profiles[speaker].gender
                if g_label in ("homme", "femme"):
                    recent_by_gender.append((idx, speaker, g_label))
                if not last_two_speakers or last_two_speakers[-1] != speaker:
                    last_two_speakers.append(speaker)
                    if len(last_two_speakers) > 2:
                        last_two_speakers.pop(0)

        groups = [para] if len(para) <= MAX_SEGMENT_CHARS else group_sentences(para, MAX_SEGMENT_CHARS)
        offset = start
        for g_idx, group in enumerate(groups):
            pos = clean_text.find(group, offset)
            pos = offset if pos < 0 else pos
            offset = pos + len(group)
            last = g_idx == len(groups) - 1
            emo = emotion_fn(group)
            if dialogue and speaker in profiles and emo:
                profiles[speaker].emotions[emo] = profiles[speaker].emotions.get(emo, 0) + 1
            segments.append(Segment(
                group, pos, pos + len(group), end_pause(group, last),
                speaker if dialogue else "",
                {"type": "dialogue" if dialogue else "narration", "speaker": speaker,
                 "gender": seg_gender, "emotion": emo},
            ))

    # Keep only characters with >= MIN_CHARACTER_LINES
    valid = {name: prof.to_dict() for name, prof in profiles.items() if prof.count >= MIN_CHARACTER_LINES}
    for seg in segments:
        if seg.meta.get("type") == "dialogue" and seg.meta.get("speaker") not in valid:
            seg.meta["speaker"] = UNKNOWN_SPEAKER
            seg.speaker = ""
    return ParsedBookContent(clean_text, segments, valid, mode="auto")


def parse_book_characters(clean_text: str, emotion_fn) -> ParsedBookContent:
    """Detect mode (tagged vs automatic) and parse characters + segments."""
    if is_tagged_text(clean_text):
        return _parse_tagged(clean_text, emotion_fn)
    return _parse_automatic(clean_text, emotion_fn)
