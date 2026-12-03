"""Speech engine worker, run as a separate process inside its own package folder.

Each heavy engine (Qwen3-TTS, Pocket TTS, Kyutai) needs library versions that
conflict with the main program (numpy, torch, transformers). It therefore runs
here, with *only* its own folder on sys.path, and talks to the program through
one JSON object per line on stdin/stdout.

Requests:  {"op": "synth"|"design"|"download"|"ping", ...}
Replies:   {"ok": true, ...} or {"ok": false, "error": "..."}
"""
from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import traceback
import unicodedata
import wave


def isolate(env_dir: str) -> None:
    """Keep the standard library, drop the program's site-packages, add the engine folder.

    The folder of this script is dropped too: it holds modules (piper.py,
    edge.py…) whose names would shadow real packages.
    """
    import os
    here = os.path.dirname(os.path.abspath(__file__)).lower()
    sys.path[:] = [p for p in sys.path
                   if "site-packages" not in p.replace("\\", "/").lower() and os.path.abspath(p or ".").lower() != here]
    sys.path.insert(0, env_dir)
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    try:
        # Windows refuses symbolic links without administrator rights: always copy files.
        import huggingface_hub.file_download as hub_files
        hub_files.are_symlinks_supported = lambda *_args, **_kwargs: False
    except Exception:
        pass


def write_wav(path: str, samples, sample_rate: int) -> None:
    """Write mono float samples (-1..1) as 16-bit WAV without numpy."""
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(sample_rate))
        out.writeframes(b"".join(struct.pack("<h", int(max(-1.0, min(1.0, float(s))) * 32767)) for s in samples))


def write_array(path: str, audio, sample_rate: int) -> None:
    """Write a numpy/torch array quickly (engine folders always provide numpy)."""
    import numpy as np
    if hasattr(audio, "detach"):
        audio = audio.detach().float().cpu().numpy()
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(int(sample_rate))
        out.writeframes(pcm.tobytes())


# ── Adapters ─────────────────────────────────────────────────────────────────
class SelfTest:
    """Tiny engine used by the automated tests (a short sine tone)."""

    def synth(self, req: dict) -> dict:
        sr = 16000
        n = int(sr * 0.05 * max(1, len(req.get("text", ""))))
        write_wav(req["out"], (0.3 * math.sin(2 * math.pi * 440 * i / sr) for i in range(n)), sr)
        return {"sr": sr}

    def download(self, _req: dict) -> dict:
        return {}


class Pocket:
    """Kyutai Pocket TTS — small model, fast on the processor, clones from a WAV."""

    def __init__(self) -> None:
        self.model = None
        self.states: dict[str, object] = {}

    def _load(self, language: str):
        if self.model is None:
            from pocket_tts import TTSModel
            self.model = TTSModel.load_model(language=language)
        return self.model

    def download(self, req: dict) -> dict:
        model = self._load(req.get("language", "french"))
        model.get_state_for_audio_prompt(req.get("voice_prompt", "estelle"))
        return {}

    def synth(self, req: dict) -> dict:
        model = self._load(req.get("language", "french"))
        prompt = req["voice"]["prompt"]
        if prompt not in self.states:
            self.states[prompt] = model.get_state_for_audio_prompt(prompt)
        audio = model.generate_audio(self.states[prompt], req["text"])
        write_array(req["out"], audio, model.sample_rate)
        return {"sr": model.sample_rate}


class Kyutai:
    """Kyutai TTS 1.6B (English/French) — long narration on a graphics card."""

    def __init__(self) -> None:
        self.model = None

    def _load(self):
        if self.model is None:
            import os
            os.environ.setdefault("NO_TORCH_COMPILE", "1")
            import torch
            torch._dynamo.config.disable = True
            from moshi.models.loaders import CheckpointInfo
            from moshi.models.tts import DEFAULT_DSM_TTS_REPO, TTSModel
            device = "cuda" if torch.cuda.is_available() else "cpu"
            info = CheckpointInfo.from_hf_repo(DEFAULT_DSM_TTS_REPO)
            self.model = TTSModel.from_checkpoint_info(info, n_q=32, temp=0.5, device=device)
        return self.model

    def download(self, req: dict) -> dict:
        model = self._load()
        model.get_voice_path(req.get("voice_prompt", "unmute-prod-website/fabieng-enhanced-v2.wav"))
        return {}

    def synth(self, req: dict) -> dict:
        import numpy as np
        import torch
        model = self._load()
        entries = model.prepare_script([req["text"]], padding_between=1)
        voice_path = model.get_voice_path(req["voice"]["prompt"])
        attributes = model.make_condition_attributes([voice_path], cfg_coef=2.0)
        result = model.generate([entries], [attributes])
        pcms = []
        with model.mimi.streaming(1), torch.no_grad():
            for frame in result.frames[model.delay_steps:]:
                pcm = model.mimi.decode(frame[:, 1:, :]).cpu().numpy()
                pcms.append(np.clip(pcm[0, 0], -1, 1))
        audio = np.concatenate(pcms, axis=-1) if pcms else np.zeros(0, dtype=np.float32)
        write_array(req["out"], audio, model.mimi.sample_rate)
        return {"sr": model.mimi.sample_rate}


class Clone:
    """Chatterbox Multilingual — clones any recorded WAV on NVIDIA GPU."""

    def __init__(self) -> None:
        self.model = None

    def _load(self):
        if self.model is None:
            import perth
            import torch
            if getattr(perth, "PerthImplicitWatermarker", None) is None:
                perth.PerthImplicitWatermarker = lambda: type(
                    "NoWatermark", (), {"apply_watermark": lambda _self, wav, sample_rate=None: wav}
                )()
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS
            device = "cuda" if torch.cuda.is_available() else "cpu"
            self.model = ChatterboxMultilingualTTS.from_pretrained(device=device)
        return self.model

    def download(self, _req: dict) -> dict:
        self._load()
        return {}

    def synth(self, req: dict) -> dict:
        from pathlib import Path
        model = self._load()
        speaker_wav = req["voice"].get("speaker_wav", "")
        if not speaker_wav or not Path(speaker_wav).exists():
            raise RuntimeError(f"Échantillon vocal introuvable : {speaker_wav}")
        lang = (req.get("language") or "fr").split("-")[0].lower()
        audio = model.generate(req["text"], audio_prompt_path=speaker_wav, language_id=lang)
        write_array(req["out"], audio, model.sr)
        return {"sr": model.sr}


ADAPTERS = {"selftest": SelfTest, "pocket": Pocket, "kyutai": Kyutai, "clone": Clone}


def serve(engine_name: str) -> None:
    """Answer requests until stdin closes.

    Libraries sometimes print on stdout; the protocol keeps the real stdout
    for itself and sends everything else to stderr (the engine log).
    """
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    protocol = sys.stdout
    sys.stdout = sys.stderr
    adapter = ADAPTERS[engine_name]()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            if isinstance(req.get("text"), str):
                req["text"] = unicodedata.normalize("NFC", req["text"])
            op = req.get("op")
            if op == "ping":
                reply = {}
            elif op in ("synth", "design", "download"):
                reply = getattr(adapter, op)(req)
            else:
                raise ValueError(f"opération inconnue : {op}")
            reply["ok"] = True
        except Exception as exc:  # report every failure to the program
            traceback.print_exc(file=sys.stderr)
            reply = {"ok": False, "error": f"{type(exc).__name__} : {exc}"}
        try:
            protocol.write(json.dumps(reply, ensure_ascii=True) + "\n")
            protocol.flush()
        except OSError:
            return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", required=True)
    parser.add_argument("--engine", required=True, choices=sorted(ADAPTERS))
    parser.add_argument("--download", action="store_true", help="télécharger les modèles puis quitter")
    parser.add_argument("--language", default="french")
    args = parser.parse_args()
    isolate(args.env)
    if args.download:
        ADAPTERS[args.engine]().download({"language": args.language})
        print("Modèles prêts.", flush=True)
        return
    serve(args.engine)


if __name__ == "__main__":
    main()
