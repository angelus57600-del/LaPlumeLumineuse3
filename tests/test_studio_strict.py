"""End-to-end narration checks with real book containers and a simulated audio sink."""
from pathlib import Path
import time

import numpy as np
import pytest

from laplume.core.book import load_book
from laplume.tts.voice_test import VoiceTestWorker


@pytest.mark.parametrize("ext", ["txt", "docx", "odt", "pdf", "epub"])
def test_strict_book(tmp_path, ext):
    path = str(tmp_path / ("roman." + ext))
    lines = ["Éloïse:Oui", "Il fait nuit.", "ELOISE : Ah!", "« Bonjour. »", "Jean-Luc:Jean-Luc"]
    if ext == "txt":
        Path(path).write_text("\n".join(lines), encoding="utf8")
    elif ext == "docx":
        from docx import Document
        doc = Document()
        for line in lines:
            doc.add_paragraph(line)
        doc.save(path)
    elif ext == "pdf":
        import fitz
        with fitz.open() as doc:
            doc.new_page().insert_text((60, 60), "\n".join(lines))
            doc.save(path)
    elif ext == "odt":
        from odf.opendocument import OpenDocumentText
        from odf.text import P
        doc = OpenDocumentText()
        for line in lines:
            doc.text.addElement(P(text=line))
        doc.save(path)
    else:
        from ebooklib import epub
        doc = epub.EpubBook()
        doc.set_identifier("roman")
        doc.set_title("Roman")
        doc.set_language("fr")
        chapter = epub.EpubHtml(title="Roman", file_name="roman.xhtml", lang="fr")
        chapter.content = "".join(f"<p>{line}</p>" for line in lines).replace("Éloïse", "<b>Éloïse</b>")
        doc.add_item(chapter)
        doc.add_item(epub.EpubNcx())
        doc.spine = [chapter]
        epub.write_epub(path, doc)
    book = load_book(path)
    assert [(s.speaker, s.text) for s in book.segments] == [
        ("Éloïse", "Oui"), ("Narrateur", "Il fait nuit."), ("Éloïse", "Ah!"),
        ("Narrateur", "« Bonjour. »"), ("Jean-Luc", "Jean-Luc")]
    assert all(book.text[s.start:s.end] == s.text for s in book.segments)
    assert book.segments[-1].start == book.text.rindex("Jean-Luc")


def test_change_during_preview(monkeypatch):
    worker = VoiceTestWorker({}, loop=True)
    blocks = []
    def write(block, sr):
        blocks.append(block.copy())
        if len(blocks) == 2:
            worker.update_fx({"gain": 2})
        if block[-1] > 1 or len(blocks) > 40:
            worker.cancel()
        time.sleep(.002)
    monkeypatch.setattr(worker._player, "write_block", write)
    monkeypatch.setattr(worker, "_render", lambda raw, sr: raw * (worker.voice_fx or {}).get("gain", 1))
    worker._play_loop(np.linspace(.6, 1, 16000, dtype=np.float32), 16000)
    assert blocks[-1][-1] > 1
    assert np.all(np.diff(np.concatenate(blocks)) >= 0)


def test_mp3_roundtrip(tmp_path):
    import soundfile as sf
    from laplume.export.audio_export import AudioExportWorker
    from laplume.ui.dialogs.voice_recorder import convert_to_reference_wav
    source = tmp_path / "source.wav"
    sf.write(source, np.sin(np.arange(24000) * .1) * .3, 24000)
    worker = AudioExportWorker([], None, None, "mp3")
    result = worker._finalize(source, tmp_path / "livre.mp3")
    assert result.suffix == ".mp3"
    wav = convert_to_reference_wav(result, tmp_path / "voix.wav")
    assert sf.info(wav).frames >= 23000


def test_local_young_cast(user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    from laplume.tts.resolver import VoiceResolver
    from laplume.core.characters import parse_strict_characters
    from laplume.core.analysis import detect_emotion
    catalog = VoiceCatalog(Config())
    resolver = VoiceResolver(catalog, "PIPER::fr_FR-siwis-medium",
                             character_genders={"Anne": "E", "Tom": "E", "Max": "A"})
    segments = parse_strict_characters("Anne:Oui!\nTom:Non!\nMax:Ah!", detect_emotion).segments
    voices = [resolver.voice_for(s) for s in segments]
    assert len({v["id"] for v in voices}) == 3
    assert [v["gender"] for v in voices] == ["enfant", "enfant", "ado"]
    assert all(not catalog.engine_of(v).online for v in voices)
    assert all(not resolver.fx_for(s).is_neutral() for s in segments)
