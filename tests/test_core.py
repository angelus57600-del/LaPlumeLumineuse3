"""Cleaning, segmentation and analysis."""
from __future__ import annotations

from laplume.core.analysis import analyze_book, analyze_for_live_reading, detect_emotion
from laplume.core.cleaning import clean_extracted_text, is_skippable, prepare_book_text, sanitize_tts_text
from laplume.core.segmentation import (
    CLONED_VOICE_SEGMENT_CHARS, MAX_SEGMENT_CHARS, detect_dialogue_speaker, detect_speaker_gender,
    make_segments, segment_at, split_for_engine, split_segments,
)

BOOK = """Le Château de Morzaque

Table des Matières ◆ Prologue – Le Feu ◆ Chapitre 1 – Lunaria ◆ Chapitre 2 – Le Souffle

© 2026 Tous droits réservés. ISBN 978-0

Chapitre 1

Le vent soufflait sur la
vallée. Aldric regardait la nature endormie, et la nature lui répondait.

— Nous partirons à l'aube, dit Aldric.

— Je viendrai aussi, répondit Melphina.

— Pas question, dit Aldric.

— Tu verras bien, dit-elle doucement.

12

Chapitre 2

— Silence, dit nature.

Melphina : Je suis là.
"""


def test_cleaning_joins_broken_lines_and_drops_page_numbers():
    text = clean_extracted_text("Le vent soufflait sur la\nvallée.\n\n12\n\nmar-\nchait vite.")
    assert "Le vent soufflait sur la vallée." in text
    assert "\n12\n" not in text and "marchait" in text


def test_skippable_paragraphs():
    assert is_skippable("Table des Matières ◆ Prologue ◆ Chapitre 1 ◆ Chapitre 2")
    assert is_skippable("© 2026 Tous droits réservés. ISBN 978-0")
    assert is_skippable("Chapitre 1")
    assert is_skippable("— Le titre encadré —")
    assert not is_skippable("— Nous partirons à l'aube, dit Aldric.")
    assert not is_skippable("Le vent soufflait sur la vallée.")


def test_segments_skip_titles_and_keep_offsets():
    text = prepare_book_text(BOOK)
    segments = make_segments(text)
    assert segments
    assert all(not s.text.startswith(("Chapitre", "Table", "©")) for s in segments)
    for seg in segments:
        assert text[seg.start:seg.end] == seg.text


def test_long_paragraph_is_split_at_550():
    para = " ".join(["Une phrase assez longue pour remplir le paragraphe."] * 40)
    segments = make_segments(para)
    assert len(segments) > 1
    assert all(len(s.text) <= MAX_SEGMENT_CHARS + 60 for s in segments)
    assert segments[-1].pause > 0 and segments[0].pause == 0.0


def test_cloned_voice_split_at_280():
    para = "Il marchait, longtemps, sous la pluie froide, " * 12 + "puis il s'arrêta."
    pieces = split_for_engine(para, CLONED_VOICE_SEGMENT_CHARS)
    assert all(len(p) <= CLONED_VOICE_SEGMENT_CHARS for p in pieces)
    segs = split_segments(make_segments(para), CLONED_VOICE_SEGMENT_CHARS)
    assert all(len(s.text) <= CLONED_VOICE_SEGMENT_CHARS for s in segs)
    assert segs[-1].pause > 0


def test_speaker_and_gender():
    assert detect_dialogue_speaker("— Je suis là, dit Harbour.") == ""
    assert detect_dialogue_speaker("Aldric : Je suis là.") == "Aldric"
    assert detect_dialogue_speaker("lunia:Bonjour !") == "Lunia"
    assert detect_dialogue_speaker("Jean-Luc : Salut") == "Jean-Luc"
    assert detect_dialogue_speaker("Narrateur : Il pleut.") == ""
    assert detect_dialogue_speaker("— Silence, dit nature.") == ""
    assert detect_dialogue_speaker("Il : rien") == ""
    assert detect_speaker_gender("— Viens, dit-elle.") == "F"
    assert detect_speaker_gender("— Viens, répondit-il.") == "M"


def test_analysis_filters_false_characters_and_toc():
    text = prepare_book_text(BOOK)
    analysis = analyze_book(text)
    assert set(analysis.characters) == {"Melphina"}
    assert all("◆" not in c.title for c in analysis.chapters)
    assert [c.title for c in analysis.chapters] == ["Chapitre 1", "Chapitre 2"]
    late = text.index("Melphina : Je suis là.")
    assert analysis.chapter_at(late) == "Chapitre 2"
    assert analysis.chapter_at(0) == ""
    assert analysis.title == "Le Château de Morzaque"
    assert "Table des Matières" not in analysis.summary


def test_live_reading_analysis_uses_only_known_characters():
    segments = make_segments(prepare_book_text(BOOK))
    analyzed = analyze_for_live_reading(segments, {"Melphina"})
    speakers = {a["speaker"] for a in analyzed}
    assert "Melphina" in speakers and "nature" not in speakers and "Aldric" not in speakers
    assert any(a["type"] == "narration" and a["speaker"] == "Narrateur" for a in analyzed)


def test_emotion_and_sanitize():
    assert detect_emotion("Il hurla de rage.") == "colère"
    assert detect_emotion("Il marchait.") == ""
    assert sanitize_tts_text("a​b  c̃") == "ab c"


def test_segment_at():
    segments = make_segments("Première phrase.\n\nDeuxième phrase.")
    assert segment_at(segments, 0) == 0
    assert segment_at(segments, segments[1].start + 3) == 1
    assert segment_at([], 5) == -1


def test_updater_version_comparison():
    from laplume.storage.updater import is_newer, parse_version
    assert parse_version("v3.1.2") == (3, 1, 2)
    assert is_newer("3.1.0", "3.0.0") is True
    assert is_newer("v3.0.1", "3.0.0") is True
    assert is_newer("3.0.0", "3.0.0") is False
    assert is_newer("2.9.9", "3.0.0") is False


def test_read_odt_preserves_paragraphs(tmp_path):
    from odf.opendocument import OpenDocumentText
    from odf.text import P
    from laplume.core.book import load_book

    odt_path = tmp_path / "test.odt"
    doc = OpenDocumentText()
    for line in ("La pluie tombait.", "Lunia : Bonjour !", "Le vent soufflait."):
        doc.text.addElement(P(text=line))
    doc.save(str(odt_path))

    book = load_book(str(odt_path))
    assert list(book.analysis.characters) == ["Lunia"]
    assert [(s.meta["speaker"], s.text) for s in book.segments] == [
        ("Narrateur", "La pluie tombait."),
        ("Lunia", "Bonjour!"),
        ("Narrateur", "Le vent soufflait."),
    ]
