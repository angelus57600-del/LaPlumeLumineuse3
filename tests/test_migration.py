"""Migration v2 → v3: merge rules, renames, positions and safety guarantees."""
from __future__ import annotations

import sys
import pytest
import json
import os
from pathlib import Path


def _write(folder: Path, name: str, data: dict, mtime: float | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if mtime:
        os.utime(path, (mtime, mtime))
    return path


def _legacy(tmp_path: Path):
    """Build two fake v2 folders mimicking the real ones."""
    book = tmp_path / "books" / "roman.txt"
    book.parent.mkdir(parents=True)
    book.write_text("Il était une fois.", encoding="utf-8")
    recent, setup = tmp_path / "recente", tmp_path / "setup"
    (setup / "recorded_voices").mkdir(parents=True)
    (setup / "recorded_voices" / "angelus.wav").write_bytes(b"RIFF")
    old_wav = r"C:\Users\X\Desktop\aide claude\liseuse\LA PLUME_LUMINEUSE_SETUP\recorded_voices\angelus.wav"
    _write(recent, "laplume_config.json", {
        "tts_engine": "xtts", "selected_voice": "XTTS::angelus", "theme": "moderne",
        "ambiance": "château", "font_size": 16,
        "custom_voices": {"xtts": [{"id": "XTTS::angelus", "name": "🎤 angelus",
                                     "engine": "xtts", "speaker_wav": old_wav}]},
        "book_meta": {str(book): {"title": "Roman", "voice_casting": {"dit": "x"},
                                  "last_chapter": "Table des Matières ◆"}},
    })
    _write(setup, "laplume_config.json", {
        "tts_engine": "edge", "selected_voice": "EDGE::fr-FR-DeniseNeural",
        "theme": "bleu moderne", "font_size": 20, "custom_colors": {"accent": "#ff0000"},
    })
    _write(recent, "liseuse_memoire.json", {
        "__library__": ["/tmp/livre_test.txt", str(book)], "__current__": "/tmp/livre_test.txt",
        str(book): {"chunk": 50, "total": 100}, "/tmp/livre_test.txt": {"chunk": 0, "total": 2},
    }, mtime=1_000)
    _write(setup, "liseuse_memoire.json", {
        "__library__": [str(book), r"Q:\absent\livre.md", str(tmp_path / "supprime.txt")],
        "__current__": str(book), str(book): {"chunk": 10, "total": 100},
    }, mtime=2_000)
    _write(recent, "voice_profiles.json", {"books": {str(book): {
        "narrator": {"voice_id": "XTTS::angelus"},
        "characters": {"Melphina": {"voice_id": "EDGE::fr-FR-HenriNeural"},
                       "a posé ce bouclier sur ma table": {"voice_id": "EDGE::x"},
                       "Saviour": {"voice_id": "XTTS::angelus"}}}}})
    return {"recente": [recent], "setup": [setup]}, book, recent, setup


@pytest.mark.skipif(sys.platform != "win32", reason="chemins avec lettre de lecteur, propres à Windows")
def test_full_migration(user_dir, tmp_path):
    from laplume.storage import migration, paths
    candidates, book, recent, setup = _legacy(tmp_path)
    before = {p: p.read_bytes() for p in list(recent.iterdir()) + list(setup.iterdir()) if p.is_file()}

    summary = migration.run_migration(candidates)
    assert summary and paths.MIGRATION_MARKER.exists()

    cfg = json.loads(paths.CONFIG_FILE.read_text(encoding="utf-8"))
    # engine → recent, renamed to Chatterbox
    assert cfg["tts_engine"] == "chatterbox"
    assert cfg["selected_voice"] == "CHATTERBOX::angelus"
    # appearance → SETUP
    assert cfg["theme"] == "Bleu moderne" and cfg["font_size"] == 20
    assert cfg["custom_colors"] == {"accent": "#ff0000"}
    assert "ambiance" not in cfg
    meta = cfg["book_meta"][str(book)]
    assert "voice_casting" not in meta and "last_chapter" not in meta
    assert meta["character_voices"] == {"Melphina": "EDGE::fr-FR-HenriNeural"}

    mem = json.loads(paths.MEMORY_FILE.read_text(encoding="utf-8"))
    assert "/tmp/livre_test.txt" not in mem["__library__"] and "/tmp/livre_test.txt" not in mem
    assert str(tmp_path / "supprime.txt") not in mem["__library__"]
    assert r"Q:\absent\livre.md" in mem["__library__"]          # unplugged drive kept
    assert mem[str(book)]["chunk"] == 10                         # SETUP file is newer
    assert mem["__current__"] == str(book)

    # legacy files untouched, .bak copies present
    for path, content in before.items():
        assert path.read_bytes() == content
    assert len(list(paths.BACKUPS_DIR.rglob("*.bak"))) == 5
    assert "/tmp/livre_test.txt" not in cfg["book_meta"]
    assert "Migration du" in paths.MIGRATION_LOG_FILE.read_text(encoding="utf-8")


def test_migration_runs_once(user_dir, tmp_path):
    from laplume.storage import migration
    candidates, *_ = _legacy(tmp_path)
    assert migration.run_migration(candidates)
    assert migration.run_migration(candidates) == []


def test_positions_tie_keeps_most_advanced():
    from laplume.storage.migration_rules import merge_memories
    a = ({"__library__": ["b"], "b": {"chunk": 5, "total": 9}}, 100.0)
    b = ({"__library__": ["b"], "b": {"chunk": 7, "total": 9}}, 100.0)
    assert merge_memories([a, b])["b"]["chunk"] == 7


@pytest.mark.skipif(sys.platform != "win32", reason="chemins avec lettre de lecteur, propres à Windows")
def test_theme_and_id_renames():
    from laplume.storage.migration_rules import THEME_MAP, rename_voice_id
    assert THEME_MAP["moderne"] == "Nuit" and THEME_MAP["noir/doré"] == "Nuit"
    assert rename_voice_id("XTTS::angelus") == "CHATTERBOX::angelus"
    assert rename_voice_id(r"C:\x\fr_FR-gilles-low.onnx") == "PIPER::fr_FR-gilles-low"
    assert rename_voice_id("EDGE::fr-FR-DeniseNeural") == "EDGE::fr-FR-DeniseNeural"


def test_no_legacy_found(user_dir, tmp_path):
    from laplume.storage import migration, paths
    summary = migration.run_migration({"recente": [tmp_path / "nope"]})
    assert any("aucune ancienne version" in line for line in summary)
    assert paths.MIGRATION_MARKER.exists()
