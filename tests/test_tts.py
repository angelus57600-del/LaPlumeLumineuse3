"""Voice rules, live AI reading and audio export (real Piper synthesis)."""
from __future__ import annotations

import wave

import pytest

from laplume.core.analysis import analyze_for_live_reading
from laplume.core.book import load_book
from laplume.core.segmentation import Segment


class FakeCatalog:
    """Minimal catalogue: one fast voice, male/female voices and a cloned voice."""

    voices = {
        "PIPER::a": {"id": "PIPER::a", "engine": "piper", "language": "fr"},
        "EDGE::m": {"id": "EDGE::m", "engine": "edge", "language": "fr"},
        "EDGE::f": {"id": "EDGE::f", "engine": "edge", "language": "fr"},
        "CHATTERBOX::moi": {"id": "CHATTERBOX::moi", "engine": "chatterbox", "language": "fr"},
    }

    def get(self, voice_id):
        return self.voices.get(voice_id or "")

    def is_slow(self, voice_id):
        return voice_id.startswith("CHATTERBOX::")

    def fast_voice(self, language="fr"):
        return self.voices["PIPER::a"]


SEGMENTS = [
    Segment("Le vent soufflait.", 0, 18, speaker="Narrateur", meta={"type": "narration", "speaker": "Narrateur"}),
    Segment("Viens.", 20, 26, speaker="Aldric", meta={"type": "dialogue", "speaker": "Aldric"}),
    Segment("Non, dit-elle.", 42, 56, speaker="Inconnue", meta={"type": "dialogue", "speaker": "Inconnue", "gender": "F"}),
    Segment("Jamais.", 60, 67, speaker="Melphina", meta={"type": "dialogue", "speaker": "Melphina"}),
]


def _assign(main, choices=None, male="", female=""):
    from laplume.tts.live_reading import assign_voices
    analyzed = analyze_for_live_reading(SEGMENTS, {"Aldric", "Melphina", "Inconnue"})
    segs, stats = assign_voices(SEGMENTS, analyzed, FakeCatalog(), main, male, female, choices or {})
    return [s.meta["voice_id"] for s in segs], stats


def test_live_narrator_uses_fast_voice_when_main_is_cloned():
    voices, stats = _assign("CHATTERBOX::moi")
    assert voices[0] == "PIPER::a" and stats["narrateur_rapide"]
    assert "CHATTERBOX::moi" not in voices          # never given automatically to a character


def test_live_character_choice_and_gender_voices():
    voices, _ = _assign("PIPER::a", {"Melphina": "CHATTERBOX::moi"}, female="EDGE::f")
    assert voices[3] == "CHATTERBOX::moi"            # explicit choice is respected
    assert voices[2] == "EDGE::f"                    # female gender → female voice
    assert voices[1] == "PIPER::a"                   # automatic → narrator/main voice


def test_resolver_standard_rules():
    from laplume.tts.resolver import ReadingParams, VoiceResolver
    resolver = VoiceResolver(FakeCatalog(), "PIPER::a", male_id="EDGE::m", female_id="EDGE::f")
    assert resolver.voice_for(Segment("Narration.", 0, 10))["id"] == "PIPER::a"
    assert resolver.voice_for(Segment("Aldric : Oui, dit-il.", 0, 20, speaker="Aldric"))["id"] == "EDGE::m"
    # Never reads the character name prefix aloud
    req_char = resolver.request_for(Segment("Lunia : Voici mon dialogue.", 0, 27, speaker="Lunia"), ReadingParams())
    assert req_char.text == "Voici mon dialogue."
    request = resolver.request_for(Segment("Il hurla de rage !", 0, 10), ReadingParams(speed=1.0, cinematic_mode=True))
    assert request.emotion == "colère" and request.speed == pytest.approx(1.12 * 0.95)


def test_registered_engines_and_edge_french_voices(user_dir):
    from laplume.storage.config import Config
    from laplume.tts.base import all_engines, get_engine
    from laplume.tts.catalog import VoiceCatalog

    names = {e.name for e in all_engines()}
    assert names == {"edge", "pocket", "kyutai", "piper", "qwen_clone"}
    edge = get_engine("edge")
    assert edge is not None
    assert get_engine("qwen") is None
    assert get_engine("chatterbox") is None
    assert get_engine("elevenlabs") is None

    by_id = {v["voice_id"]: v for v in edge.system_voices()}
    for required in (
        "fr-FR-DeniseNeural",
        "fr-FR-VivienneMultilingualNeural",
        "fr-FR-HenriNeural",
        "fr-FR-RemyMultilingualNeural",
        "fr-FR-EloiseNeural",
    ):
        assert required in by_id
    assert by_id["fr-FR-EloiseNeural"]["gender"] == "enfant"
    assert by_id["fr-FR-DeniseNeural"]["gender"] == "femme"
    assert by_id["fr-FR-HenriNeural"]["gender"] == "homme"

    # Config keeps Edge TTS selection intact
    cfg = Config()
    cfg.set("tts_engine", "edge")
    cfg.set("selected_voice", "EDGE::fr-FR-DeniseNeural")
    reloaded = Config(cfg.path)
    assert reloaded.get("tts_engine") == "edge"
    assert reloaded.get("selected_voice") == "EDGE::fr-FR-DeniseNeural"

    catalog = VoiceCatalog(reloaded)
    assert catalog.get("EDGE::fr-FR-EloiseNeural") is not None


@pytest.fixture()
def piper_ready(user_dir):
    from laplume.storage.config import Config
    from laplume.tts.base import get_engine
    from laplume.tts.catalog import VoiceCatalog
    if not get_engine("piper").available():
        pytest.skip("piper-tts absent")
    catalog = VoiceCatalog(Config())
    if not catalog.get("PIPER::fr_FR-upmc-medium"):
        pytest.skip("voix Piper absente")
    return catalog


def test_export_wav_srt_and_chapters(piper_ready, tmp_path):
    from laplume.export.audio_export import AudioExportWorker, build_jobs
    from laplume.tts.resolver import ReadingParams, VoiceResolver
    source = tmp_path / "livre.txt"
    source.write_text("Chapitre 1\n\nIl était une fois.\n\nChapitre 2\n\n— Bonjour, dit-elle.", encoding="utf-8")
    book = load_book(str(source))
    jobs = build_jobs(tmp_path / "out.wav", book.segments, book.analysis.chapters, per_chapter=True)
    assert len(jobs) == 2 and "01 Chapitre 1" in jobs[0].path.name
    resolver = VoiceResolver(piper_ready, "PIPER::fr_FR-upmc-medium")
    worker = AudioExportWorker(jobs, resolver, ReadingParams(), "wav", with_srt=True)
    results = []
    worker.done.connect(results.append)
    worker.failed.connect(lambda msg: results.append("ERREUR " + msg))
    worker.run()                                      # synchronous for the test
    assert results and not results[0].startswith("ERREUR")
    for job in jobs:
        with wave.open(str(job.path)) as wav:
            assert wav.getnframes() > 1000
        assert job.path.with_suffix(".srt").read_text(encoding="utf-8").startswith("1\n00:00:00,000")


def test_voice_pack_round_trip(user_dir, tmp_path):
    """A recorded voice exported by one user is imported by another."""
    from laplume.storage import paths
    from laplume.tts.voice_pack import export_voice, import_voice
    wav = paths.RECORDED_VOICES_DIR / "Ma voix.wav"
    wav.write_bytes(b"RIFF....WAVE")
    voice = {"id": "CHATTERBOX::Ma voix", "name": "Ma voix", "engine": "chatterbox", "gender": "homme",
             "language": "fr", "speaker_wav": paths.to_portable(wav)}
    pack = export_voice(voice, tmp_path / "partage", author="Angelus")
    assert pack.suffix == ".plumevoix"
    wav.unlink()                                       # simulate another computer
    imported = import_voice(pack)
    assert imported["id"] == "CHATTERBOX::Ma voix" and imported["author"] == "Angelus"
    assert (paths.RECORDED_VOICES_DIR / "Ma voix.wav").read_bytes() == b"RIFF....WAVE"


def test_default_voice_is_natural(user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    catalog = VoiceCatalog(Config())
    from laplume.tts.isolated import has_nvidia_gpu
    voice = catalog.default_voice("fr")
    assert voice["id"] == "PIPER::fr_FR-siwis-medium"
    ordered_ids = {v["id"] for v in catalog.ordered("fr")}
    assert {"PIPER::fr_FR-siwis-medium", "PIPER::fr_FR-tom-medium", "PIPER::fr_FR-upmc-medium"} <= ordered_ids
    assert (catalog.get("KYUTAI::fabien") is not None) == has_nvidia_gpu()
    assert catalog.get("QWEN::Vivian") is None
    assert catalog.needs_install(voice) or catalog.is_usable(voice)
    offline = catalog.offline_voice()
    assert offline is not None and offline["engine"] in ("pocket", "piper")


def test_isolated_worker_round_trip(user_dir, tmp_path, monkeypatch):
    """The worker process answers through the JSON protocol (self-test engine, no download)."""
    from laplume.tts import isolated
    from laplume.tts.base import SynthRequest
    monkeypatch.setattr(isolated.paths, "ENGINES_DIR", tmp_path / "engines")
    (tmp_path / "engines" / "test").mkdir(parents=True)

    class SelfTestEngine(isolated.IsolatedEngine):
        name, label, env = "selftest", "Test", "test"

        def available(self):
            return True

    engine = SelfTestEngine()
    try:
        audio, sr = engine.synthesize({"id": "T"}, SynthRequest("Bonjour"))
        assert sr == 16000 and len(audio) > 1000
    finally:
        engine.client.close()


def test_online_voice_failure_falls_back_to_local_engine():
    """Edge refusing a passage must not stop the reading (bug: fallback used the wrong engine)."""
    import numpy as np
    from laplume.tts import prefetch
    from laplume.tts.base import EngineError, SynthRequest

    calls = []

    class Online:
        name, online = "edge", True

        def synthesize(self, voice, request):
            calls.append("edge")
            raise EngineError("No audio was received")

    class Local:
        def synthesize(self, voice, request):
            calls.append("local")
            return np.zeros(100, dtype=np.float32), 24000

    class Catalog:
        def offline_voice(self):
            return {"id": "POCKET::estelle", "engine": "pocket"}

    worker = prefetch.ReadingWorker.__new__(prefetch.ReadingWorker)
    worker.resolver = type("R", (), {"catalog": Catalog()})()
    worker._offline, worker._stop = False, __import__("threading").Event()
    worker.status = type("S", (), {"emit": staticmethod(lambda msg: None)})()
    original = prefetch.get_engine
    prefetch.get_engine = lambda name: Local()
    try:
        audio, sr = worker._synthesize_online_safe(Online(), {}, SynthRequest("x"))
    finally:
        prefetch.get_engine = original
    assert sr == 24000 and calls == ["edge", "edge", "local"]


def test_audio_cache_round_trip_and_eviction():
    import numpy as np
    from laplume.tts.audio_cache import AudioCache, cache_key
    cache = AudioCache(max_bytes=5000)
    k1 = cache_key("EDGE::v", "Bonjour", 1.0, "+0Hz", "")
    k2 = cache_key("EDGE::v", "Au revoir", 1.0, "+0Hz", "")
    clip = np.linspace(-0.5, 0.5, 1500, dtype=np.float32)  # 3000 bytes as int16
    cache.put(k1, clip, 24000)
    got, sr = cache.get(k1)
    assert sr == 24000 and len(got) == 1500 and np.allclose(got, clip, atol=1e-3)
    cache.put(k2, clip, 24000)  # exceeds 5000 bytes -> evicts k1
    assert cache.get(k1) is None and cache.get(k2) is not None


def test_clamp_speed_and_voice_test_worker():
    from laplume.tts.base import get_engine
    from laplume.tts.voice_test import VoiceTestWorker

    piper = get_engine("piper")
    assert piper.clamp_speed("1.2") == 1.2
    assert piper.clamp_speed("invalid") == 1.0

    worker = VoiceTestWorker({"id": "PIPER::fr_FR-siwis-medium", "engine": "piper"}, speed=1.1, text="Réplique test")
    assert worker.speed == 1.1
    assert worker.text == "Réplique test"
    worker.cancel()


def test_local_engine_permission_error_falls_back_to_piper():
    import numpy as np
    from laplume.tts import prefetch
    from laplume.tts.base import EngineError, SynthRequest

    class BrokenPocket:
        name, label, online = "pocket", "Pocket TTS", False

        def synthesize(self, voice, request):
            raise EngineError("PermissionError : [Errno 13] Permission denied")

    class Piper:
        def synthesize(self, voice, request):
            return np.zeros(100, dtype=np.float32), 22050

    class Catalog:
        def offline_voice(self):
            return {"id": "PIPER::fr_FR-siwis-medium", "name": "Siwis", "engine": "piper"}

    worker = prefetch.ReadingWorker.__new__(prefetch.ReadingWorker)
    worker.resolver = type("R", (), {"catalog": Catalog()})()
    worker._offline, worker._stop = False, __import__("threading").Event()
    worker.status = type("S", (), {"emit": staticmethod(lambda msg: None)})()
    original = prefetch.get_engine
    prefetch.get_engine = lambda name: Piper()
    try:
        audio, sr = worker._synthesize_online_safe(BrokenPocket(), {}, SynthRequest("x"))
    finally:
        prefetch.get_engine = original
    assert sr == 22050 and len(audio) == 100


def test_all_engines_support_speed_presets_and_time_stretch():
    import numpy as np
    from laplume.tts.base import all_engines, time_stretch

    for engine in all_engines():
        for preset in (1.0, 1.25, 1.35, 1.45, 1.5, 1.75, 2.0):
            assert engine.clamp_speed(preset) == pytest.approx(preset), (engine.name, preset)

    sr = 24000
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    tone = 0.3 * np.sin(2 * np.pi * 220 * t).astype(np.float32)
    assert np.array_equal(time_stretch(tone, sr, 1.0), tone)
    faster = time_stretch(tone, sr, 1.35)
    assert abs(len(faster) - int(round(sr / 1.35))) < 64
    assert float(np.max(np.abs(faster))) <= 1.0


def test_distinct_voices_for_different_characters(user_dir):
    from laplume.storage.config import Config
    from laplume.tts.catalog import VoiceCatalog
    from laplume.tts.resolver import VoiceResolver

    catalog = VoiceCatalog(Config())
    resolver = VoiceResolver(
        catalog,
        main_voice_id="EDGE::fr-FR-HenriNeural",
        narrator_id="EDGE::fr-FR-HenriNeural",
        character_genders={"Kael": "M", "Marc": "M", "Lunia": "F", "Clara": "F", "Léo": "E"},
        language="fr",
    )
    v_narr = resolver.voice_for(Segment("La nuit tombait.", 0, 15, speaker="Narrateur", meta={"type": "narration", "speaker": "Narrateur"}))
    v_kael_1 = resolver.voice_for(Segment("Bonjour.", 16, 24, speaker="Kael", meta={"type": "dialogue", "speaker": "Kael", "gender": "M"}))
    v_marc = resolver.voice_for(Segment("Salut.", 25, 31, speaker="Marc", meta={"type": "dialogue", "speaker": "Marc", "gender": "M"}))
    v_lunia = resolver.voice_for(Segment("Coucou.", 32, 39, speaker="Lunia", meta={"type": "dialogue", "speaker": "Lunia", "gender": "F"}))
    v_clara = resolver.voice_for(Segment("Allons-y.", 40, 49, speaker="Clara", meta={"type": "dialogue", "speaker": "Clara", "gender": "F"}))
    v_leo = resolver.voice_for(Segment("Trop bien!", 50, 60, speaker="Léo", meta={"type": "dialogue", "speaker": "Léo", "gender": "E"}))
    v_kael_2 = resolver.voice_for(Segment("À demain.", 61, 70, speaker="Kael", meta={"type": "dialogue", "speaker": "Kael", "gender": "M"}))

    assert v_narr["id"] == "EDGE::fr-FR-HenriNeural"
    assert v_kael_1["id"] == v_kael_2["id"]                     # same character keeps same voice
    assert v_kael_1["id"] != v_marc["id"]                       # two men get distinct male voices
    assert v_kael_1["gender"] == "homme" and v_marc["gender"] == "homme"
    assert v_lunia["id"] != v_clara["id"]                       # two women get distinct female voices
    assert v_lunia["gender"] == "femme" and v_clara["gender"] == "femme"
    assert v_leo["id"] == "EDGE::fr-FR-EloiseNeural"            # child gets child voice
    assert len({v_narr["id"], v_kael_1["id"], v_marc["id"], v_lunia["id"], v_clara["id"], v_leo["id"]}) == 6


def test_voice_fx_presets_and_parselmouth_transform():
    import numpy as np
    from laplume.tts.resolver import ReadingParams, VoiceResolver
    from laplume.tts.voice_fx import (
        SPECIAL_FILTERS, STUDIO_PRESETS, VoiceTransform, apply_voice_transform, humanize_audio,
    )

    assert [name for name, _ in STUDIO_PRESETS] == [
        "Normal", "Enfant", "Adolescent", "Femme douce", "Homme grave", "Vieillard",
        "Chuchotement", "Monstre / Démon", "Robot / IA", "Voix intérieure / Télépathie",
    ]
    child = VoiceTransform.from_preset("Enfant")
    assert child.pitch_semitones == 4.0 and child.formant_ratio == 1.22 and child.speed == 1.05
    assert child.preset_name() == "Enfant"

    sr = 24000
    t = np.linspace(0, 0.8, int(sr * 0.8), endpoint=False, dtype=np.float32)
    sig = (0.35 * np.sin(2 * np.pi * 160 * t) + 0.15 * np.sin(2 * np.pi * 320 * t)).astype(np.float32)

    same, sr_same = apply_voice_transform(sig, sr, VoiceTransform())
    assert sr_same == sr and np.array_equal(same, sig)

    # Test every Studio preset + special filter (Pedalboard + Parselmouth)
    for preset_name, _ in STUDIO_PRESETS:
        if preset_name == "Normal":
            continue
        out, sr_out = apply_voice_transform(sig, sr, VoiceTransform.from_preset(preset_name))
        assert sr_out == sr and len(out) > 1000
        assert not np.any(np.isnan(out)) and float(np.max(np.abs(out))) <= 1.0

    for flt in SPECIAL_FILTERS:
        if flt == "Aucun":
            continue
        out, sr_out = apply_voice_transform(sig, sr, VoiceTransform(special_filter=flt))
        assert sr_out == sr and len(out) > 1000 and not np.any(np.isnan(out))

    # Humanization: off returns unchanged, long sentence prepends a soft natural breath
    h_off, _ = humanize_audio(sig, sr, level="off", text="Une phrase très longue " * 10)
    assert np.array_equal(h_off, sig)
    h_short, _ = humanize_audio(sig, sr, level="naturel", text="Bonjour.")
    h_long, _ = humanize_audio(sig, sr, level="naturel", text="La pluie tambourinait doucement contre les vitres de la vieille librairie silencieuse et chaleureuse.")
    assert len(h_long) > len(h_short) + int(sr * 0.15)
    assert not np.any(np.isnan(h_long)) and float(np.max(np.abs(h_long))) <= 1.0

    # Resolver attaches narrator_fx, character_fx and humanize cleanly
    resolver = VoiceResolver(
        FakeCatalog(), "PIPER::a",
        narrator_fx=VoiceTransform.from_preset("Homme grave").to_dict(),
        character_fx={"Léo": child.to_dict()},
        humanize="naturel",
    )
    req_narr = resolver.request_for(Segment("La pluie tombait.", 0, 17, speaker="Narrateur", meta={"type": "narration", "speaker": "Narrateur"}), ReadingParams())
    req_leo = resolver.request_for(Segment("Trop bien!", 18, 28, speaker="Léo", meta={"type": "dialogue", "speaker": "Léo"}), ReadingParams())
    req_other = resolver.request_for(Segment("Bonjour.", 29, 37, speaker="Kael", meta={"type": "dialogue", "speaker": "Kael"}), ReadingParams())
    assert req_narr.voice_fx["pitch_semitones"] == -3.0
    assert req_leo.voice_fx["formant_ratio"] == 1.22
    assert req_other.voice_fx is None
    assert req_narr.humanize == "naturel"

    # Full parameter transform + pause_scale
    custom = VoiceTransform(
        pitch_semitones=1.3, formant_ratio=1.04, speed=0.92,
        pitch_range=1.35, volume_pct=115, bass_db=2.5, treble_db=-1.5, pause_scale=1.5,
    )
    assert custom.preset_name() == "Personnalisé"
    out_custom, sr_custom = apply_voice_transform(sig, sr, custom)
    assert sr_custom == sr and len(out_custom) > 1000
    assert not np.any(np.isnan(out_custom)) and float(np.max(np.abs(out_custom))) <= 1.0
    r_pause = VoiceResolver(FakeCatalog(), "PIPER::a", narrator_fx=custom.to_dict())
    seg_p = Segment("Phrase.", 0, 7, pause=0.4, speaker="Narrateur", meta={"type": "narration", "speaker": "Narrateur"})
    assert r_pause.cinematic_pause(seg_p, ReadingParams()) == pytest.approx(0.6)
