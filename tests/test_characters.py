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


def test_auto_mode_rules_pronoun_alternation_merge_and_rejection():
    prepared = prepare_book_text(AUTO_BOOK)
    parsed = parse_book_characters(prepared, detect_emotion)

    assert parsed.mode == "auto"
    # False character 'nature' / 'dit' rejected
    assert "nature" not in parsed.characters
    assert "dit" not in parsed.characters

    # Fusion 'le capitaine Personnage A' -> 'Personnage A'
    assert "Personnage A" in parsed.characters
    assert "Personnage B" in parsed.characters

    dialogue_segs = [s for s in parsed.segments if s.meta.get("type") == "dialogue"]
    # 0: le capitaine Personnage A -> merged to Personnage A
    assert dialogue_segs[0].meta["speaker"] == "Personnage A"
    # 1: Personnage B
    assert dialogue_segs[1].meta["speaker"] == "Personnage B"
    # 2: dit-elle -> attributed to Personnage B (female)
    assert dialogue_segs[2].meta["speaker"] == "Personnage B"
    # 3 & 4: two-person exchange without incise -> alternates back to Personnage A then Personnage B
    assert dialogue_segs[3].meta["speaker"] == "Personnage A"
    assert dialogue_segs[4].meta["speaker"] == "Personnage B"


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
