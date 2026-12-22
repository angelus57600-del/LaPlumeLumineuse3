"""Microsoft Edge neural voices — free, internet required.

Emotions are rendered with speech rate and pitch only. (SSML styles are not
supported by edge-tts; the v2 SETUP attempt crashed on an undefined
``style_degree`` and is intentionally not reintroduced.)
"""
from __future__ import annotations

import asyncio

from .base import (Audio, Engine, EngineError, SynthRequest, decode_audio_file, finish_audio,
                   register, remove_quietly, smooth_audio, temp_audio_path, trim_silence)

PREFIX = "EDGE::"
# language → [(display name, Edge voice, gender)]
EDGE_VOICES: dict[str, list[tuple[str, str, str]]] = {
    "fr": [
        # Voix HD nouvelle génération (Multilingues — les plus naturelles et humaines)
        ("Vivienne — féminine HD (très naturelle)", "fr-FR-VivienneMultilingualNeural", "femme"),
        ("Rémy — masculin HD (très naturel)", "fr-FR-RemyMultilingualNeural", "homme"),
        ("Ava — ado / jeune femme HD (très naturelle)", "en-US-AvaMultilingualNeural", "ado"),
        ("Emma — ado / jeune femme HD (pétillante)", "en-US-EmmaMultilingualNeural", "ado"),
        ("Florian — ado / jeune homme HD (naturel)", "de-DE-FlorianMultilingualNeural", "ado"),
        ("Thalita — jeune femme HD (dynamique)", "pt-BR-ThalitaMultilingualNeural", "femme"),
        ("Seraphina — féminine HD (posée, douce)", "de-DE-SeraphinaMultilingualNeural", "femme"),
        ("Brian — masculin HD (chaleureux, narration)", "en-US-BrianMultilingualNeural", "homme"),
        ("Giuseppe — masculin HD (expressif)", "it-IT-GiuseppeMultilingualNeural", "homme"),
        ("William — masculin HD (calme, naturel)", "en-AU-WilliamMultilingualNeural", "homme"),
        # Enfant native française
        ("Éloïse — enfant (native française)", "fr-FR-EloiseNeural", "enfant"),
        # Voix françaises natives (France, Belgique, Suisse, Québec)
        ("Denise — féminine (douce)", "fr-FR-DeniseNeural", "femme"),
        ("Henri — masculin (narration posée)", "fr-FR-HenriNeural", "homme"),
        ("Yvette — féminine (chaleureuse)", "fr-FR-YvetteNeural", "femme"),
        ("Yves — masculin (clair)", "fr-FR-YvesNeural", "homme"),
        ("Charline — féminine (belge, chaleureuse)", "fr-BE-CharlineNeural", "femme"),
        ("Gérard — masculin (belge, posé)", "fr-BE-GerardNeural", "homme"),
        ("Ariane — féminine (suisse, claire)", "fr-CH-ArianeNeural", "femme"),
        ("Fabrice — masculin (suisse, posé)", "fr-CH-FabriceNeural", "homme"),
        ("Sylvie — féminine (québécoise)", "fr-CA-SylvieNeural", "femme"),
        ("Jean — masculin (québécois)", "fr-CA-JeanNeural", "homme"),
        ("Antoine — jeune homme (québécois)", "fr-CA-AntoineNeural", "homme"),
        ("Thierry — masculin (québécois)", "fr-CA-ThierryNeural", "homme"),
    ],
    "en-US": [("Jenny — féminine", "en-US-JennyNeural", "femme"), ("Aria — féminine", "en-US-AriaNeural", "femme"),
              ("Guy — masculin", "en-US-GuyNeural", "homme"), ("Davis — masculin", "en-US-DavisNeural", "homme")],
    "en-GB": [("Libby — féminine", "en-GB-LibbyNeural", "femme"), ("Sonia — féminine", "en-GB-SoniaNeural", "femme"),
              ("Ryan — masculin", "en-GB-RyanNeural", "homme"), ("Thomas — masculin", "en-GB-ThomasNeural", "homme")],
    "de": [("Katja — féminine", "de-DE-KatjaNeural", "femme"), ("Conrad — masculin", "de-DE-ConradNeural", "homme")],
    "es": [("Elena — féminine", "es-ES-ElenaNeural", "femme"), ("Alvaro — masculin", "es-ES-AlvaroNeural", "homme")],
    "it": [("Elsa — féminine", "it-IT-ElsaNeural", "femme"), ("Diego — masculin", "it-IT-DiegoNeural", "homme")],
    "pt-BR": [("Francisca — féminine", "pt-BR-FranciscaNeural", "femme"),
              ("Antonio — masculin", "pt-BR-AntonioNeural", "homme")],
    "ja": [("Nanami — féminine", "ja-JP-NanamiNeural", "femme"), ("Keita — masculin", "ja-JP-KeitaNeural", "homme")],
    "zh-CN": [("Xiaoxiao — féminine", "zh-CN-XiaoxiaoNeural", "femme"),
              ("Yunyang — masculin", "zh-CN-YunyangNeural", "homme")],
}
BASE_RATE_OFFSET = 0    # Edge's own pace is the most natural


def edge_rate(speed: float) -> str:
    """'+20%' style rate string for a speed multiplier."""
    return f"{int(round((speed - 1.0) * 100)) + BASE_RATE_OFFSET:+d}%"


class EdgeEngine(Engine):
    """Online voices through edge-tts."""

    name = "edge"
    label = "Microsoft Edge (en ligne)"
    online = True
    module = "edge_tts"
    speed_range = (0.5, 2.5)

    def unavailable_reason(self) -> str:
        return "Le module edge-tts n'est pas installé : pip install edge-tts"

    def system_voices(self) -> list[dict]:
        return [{"id": PREFIX + vid, "name": name, "engine": self.name, "language": lang,
                 "gender": gender, "voice_id": vid}
                for lang, items in EDGE_VOICES.items() for name, vid, gender in items]

    def synthesize(self, voice: dict, request: SynthRequest) -> Audio:
        import edge_tts
        tmp = temp_audio_path(".mp3")
        # MultilingualNeural voices sound robotic when mechanically pitch-shifted:
        # keep their native prosody intact and let rate/pauses carry the expression.
        # MultilingualNeural voices keep their ultra-human native prosody best at +0Hz
        vid = voice["voice_id"]
        pitch = "+0Hz" if "Multilingual" in vid else (request.pitch or "+0Hz")
        try:
            communicate = edge_tts.Communicate(
                request.text, vid, rate=edge_rate(self.clamp_speed(request.speed)),
                pitch=pitch)
            loop = asyncio.new_event_loop()
            try:
                loop.run_until_complete(communicate.save(tmp))
            finally:
                loop.close()
            audio, sr = decode_audio_file(tmp)
        except Exception as exc:
            raise EngineError(f"Voix Edge indisponible (connexion internet ?) : {exc}") from exc
        finally:
            remove_quietly(tmp)
        audio = trim_silence(audio, sr)
        audio = smooth_audio(audio, sr)
        return finish_audio(audio, request.volume), sr


ENGINE = register(EdgeEngine())
