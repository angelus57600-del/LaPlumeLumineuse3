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


SEGMENTS = [Segment("Le vent soufflait.", 0, 18), Segment("— Viens, dit Aldric.", 20, 40, speaker="Aldric"),
            Segment("— Non, dit-elle.", 42, 58), Segment("— Jamais, dit Melphina.", 60, 82, speaker="Melphina")]


def _assign(main, choices=None, male="", female=""):
    from laplume.tts.live_reading import assign_voices
    analyzed = analyze_for_live_reading(SEGMENTS, {"Aldric", "Melphina"})
    segs, stats = assign_voices(SEGMENTS, analyzed, FakeCatalog(), main, male, female, choices or {})
    return [s.meta["voice_id"] for s in segs], stats


def test_live_narrator_uses_fast_voice_when_main_is_cloned():
    voices, stats = _assign("CHATTERBOX::moi")
    assert voices[0] == "PIPER::a" and stats["narrateur_rapide"]
    assert "CHATTERBOX::moi" not in voices          # never given automatically to a character


def test_live_character_choice_and_gender_voices():
    voices, _ = _assign("PIPER::a", {"Melphina": "CHATTERBOX::moi"}, female="EDGE::f")
    assert voices[3] == "CHATTERBOX::moi"            # explicit choice is respected
    assert voices[2] == "EDGE::f"                    # « dit-elle » → female voice
    assert voices[1] == "PIPER::a"                   # automatic → main voice


def test_resolver_standard_rules():
    from laplume.tts.resolver import ReadingParams, VoiceResolver
    resolver = VoiceResolver(FakeCatalog(), "PIPER::a", male_id="EDGE::m", female_id="EDGE::f")
    assert resolver.voice_for(Segment("Narration.", 0, 10))["id"] == "PIPER::a"
    assert resolver.voice_for(Segment("— Oui, dit-il.", 0, 10))["id"] == "EDGE::m"
    request = resolver.request_for(Segment("Il hurla de rage !", 0, 10), ReadingParams(speed=1.0, cinematic_mode=True))
    assert request.emotion == "colère" and request.speed == pytest.approx(1.06 * 0.95)


def test_removed_engines_not_registered():
    from laplume.tts.base import all_engines, get_engine
    names = {e.name for e in all_engines()}
    assert names == {"pocket", "kyutai", "piper"}
    assert get_engine("edge") is None
    assert get_engine("qwen") is None
    assert get_engine("chatterbox") is None
    assert get_engine("elevenlabs") is None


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
