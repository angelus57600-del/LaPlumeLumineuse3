"""Tests for tagged and automatic character detection (Personnage A / Personnage B)."""
from __future__ import annotations

from laplume.core.analysis import detect_emotion
from laplume.core.characters import NARRATOR, parse_book_characters
from laplume.core.cleaning import prepare_book_text

TAGGED_BOOK = """#personnages
Narrateur = homme
Personnage A = homme, voix posée | alias : Capitaine A
Personnage B = femme, voix douce
#fin

Le matin était calme dans la maison.

[Personnage A|joie] « Bonjour, as-tu bien dormi ? » demanda-t-il en posant sa tasse.

[Capitaine A] « Le café est prêt sur la table. »

[Personnage B] « Merci, je descends tout de suite. » répondit-elle avec le sourire.
"""

AUTO_BOOK = """Le soleil entrait par la fenêtre de la cuisine.

— Le pain est encore chaud, dit le capitaine Personnage A.

— J'arrive dans une minute, répondit Personnage B.

— Prends ton temps, dit-elle ensuite en riant.

— On sort faire les courses ?

— D'accord, je prends mon manteau.

— Silence, dit nature.
"""


def test_tagged_mode_strips_header_and_tags_and_splits_incise():
    prepared = prepare_book_text(TAGGED_BOOK)
    parsed = parse_book_characters(prepared, detect_emotion)

    assert parsed.mode == "tagged"
    assert "#personnages" not in parsed.display_text
    assert "#fin" not in parsed.display_text
    assert "[Personnage A" not in parsed.display_text
    assert "[Capitaine A]" not in parsed.display_text
    assert "[Personnage B]" not in parsed.display_text

    joined = " ".join(s.text for s in parsed.segments)
    assert "#personnages" not in joined and "[" not in joined

    # Incises are read by the narrator, quotes by the character
    assert any(s.meta["speaker"] == "Personnage A" and "as-tu bien dormi" in s.text for s in parsed.segments)
    assert any(s.meta["speaker"] == NARRATOR and "demanda-t-il en posant sa tasse" in s.text for s in parsed.segments)
    assert any(s.meta["speaker"] == "Personnage B" and "Merci, je descends tout de suite" in s.text for s in parsed.segments)
    assert any(s.meta["speaker"] == NARRATOR and "répondit-elle avec le sourire" in s.text for s in parsed.segments)

    # Alias resolved to Personnage A
    assert parsed.characters["Personnage A"]["count"] == 2
    assert parsed.characters["Personnage B"]["count"] == 1


def test_auto_mode_strict_colon_format_and_narrator_fallback():
    prepared = prepare_book_text(AUTO_BOOK)
    parsed = parse_book_characters(prepared, detect_emotion)

    assert parsed.mode == "auto"
    # No "Nom : Dialogue" lines in AUTO_BOOK -> no characters invented, all read by Narrateur
    assert parsed.characters == {}
    assert all(s.meta["speaker"] == NARRATOR and s.meta["type"] == "narration" for s in parsed.segments)


def test_narration_lunia_verification_scenario():
    """Exact verification scenario: narration -> Lunia : dialogue -> narration."""
    from laplume.tts.live_reading import assign_voices
    from laplume.tts.resolver import ReadingParams, VoiceResolver
    from laplume.core.analysis import analyze_for_live_reading

    story = (
        "La nuit tombait doucement sur la forêt et Lunia observait les étoiles en silence.\n\n"
        "Lunia : Voici mon dialogue.\n\n"
        "Le vent reprit aussitôt entre les arbres anciens."
    )
    prepared = prepare_book_text(story)
    parsed = parse_book_characters(prepared, detect_emotion)

    assert list(parsed.characters) == ["Lunia"]
    assert len(parsed.segments) == 3

    # 1. Pure narration -> Narrateur
    assert parsed.segments[0].meta["speaker"] == NARRATOR
    assert parsed.segments[0].meta["type"] == "narration"

    # 2. Lunia : Voici mon dialogue. -> Lunia, prefix completely stripped
    assert parsed.segments[1].meta["speaker"] == "Lunia"
    assert parsed.segments[1].meta["type"] == "dialogue"
    assert parsed.segments[1].text == "Voici mon dialogue."
    assert "Lunia" not in parsed.segments[1].text

    # 3. Return to narration -> Narrateur
    assert parsed.segments[2].meta["speaker"] == NARRATOR
    assert parsed.segments[2].meta["type"] == "narration"

    # Check VoiceResolver & TTS request text
    class Catalog:
        voices = {
            "EDGE::fr-FR-HenriNeural": {"id": "EDGE::fr-FR-HenriNeural", "engine": "edge", "language": "fr"},
            "EDGE::fr-FR-DeniseNeural": {"id": "EDGE::fr-FR-DeniseNeural", "engine": "edge", "language": "fr"},
        }
        def get(self, vid): return self.voices.get(vid or "")
        def is_slow(self, vid): return False
        def fast_voice(self, language="fr"): return self.voices["EDGE::fr-FR-HenriNeural"]

    resolver = VoiceResolver(
        Catalog(),
        "EDGE::fr-FR-HenriNeural",
        narrator_id="EDGE::fr-FR-HenriNeural",
        character_voices={"Lunia": "EDGE::fr-FR-DeniseNeural"},
    )
    assert resolver.voice_for(parsed.segments[0])["id"] == "EDGE::fr-FR-HenriNeural"
    assert resolver.voice_for(parsed.segments[1])["id"] == "EDGE::fr-FR-DeniseNeural"
    assert resolver.voice_for(parsed.segments[2])["id"] == "EDGE::fr-FR-HenriNeural"
    req = resolver.request_for(parsed.segments[1], ReadingParams())
    assert req.text == "Voici mon dialogue."

    # Also verify live reading assignment
    analyzed = analyze_for_live_reading(parsed.segments, set(parsed.characters))
    live_segs, _ = assign_voices(
        parsed.segments, analyzed, Catalog(),
        "EDGE::fr-FR-HenriNeural", "", "",
        {"Lunia": "EDGE::fr-FR-DeniseNeural"},
        narrator_id="EDGE::fr-FR-HenriNeural",
    )
    assert [s.meta["voice_id"] for s in live_segs] == [
        "EDGE::fr-FR-HenriNeural",
        "EDGE::fr-FR-DeniseNeural",
        "EDGE::fr-FR-HenriNeural",
    ]


def test_colon_variants_case_accents_hyphens_and_single_newlines():
    story = (
        "Il pleuvait sur la ville.\n"
        "lunia:Bonjour à tous !\n"
        "Jean-Luc : Comment vas-tu ?\n"
        "Éloïse : Très bien !\n"
        "Narrateur : Puis le calme revint.\n"
        "Marie Anne:À demain."
    )
    parsed = parse_book_characters(prepare_book_text(story), detect_emotion)
    assert set(parsed.characters) == {"Lunia", "Jean-Luc", "Éloïse", "Marie Anne"}
    assert NARRATOR not in parsed.characters

    by_text = [(s.meta["speaker"], s.text) for s in parsed.segments]
    assert by_text == [
        (NARRATOR, "Il pleuvait sur la ville."),
        ("Lunia", "Bonjour à tous!"),
        ("Jean-Luc", "Comment vas-tu?"),
        ("Éloïse", "Très bien!"),
        (NARRATOR, "Puis le calme revint."),
        ("Marie Anne", "À demain."),
    ]


def test_auto_gender_deduction_from_story_context():
    story = """Personnage A entra dans la pièce. Il posa son sac sur la table.

Personnage A : Bonjour tout le monde.

Personnage B sourit doucement. Elle ouvrit la fenêtre.

Personnage B : Il fait beau ce matin.

Personnage A : Oui, allons marcher.

Personnage B : Avec plaisir.
"""
    parsed = parse_book_characters(prepare_book_text(story), detect_emotion)
    assert parsed.characters["Personnage A"]["gender"] == "M"
    assert parsed.characters["Personnage B"]["gender"] == "F"
