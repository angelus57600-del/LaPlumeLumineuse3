"""Speech engine worker, run as a separate process inside its own package folder.

Each heavy engine (Qwen3-TTS, Pocket TTS, Kyutai) needs library versions that
conflict with the main program (numpy, torch, transformers). It therefore runs
here, with *only* its own folder on sys.path, and talks to the program through
one JSON object per line on stdin/stdout.

Requests:  {"op": "synth"|"synth_batch"|"design"|"download"|"ping", ...}
Replies:   {"ok": true, ...} or {"ok": false, "error": "..."}
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import math
import struct
import sys
import time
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
            import os
            try:
                import torch
                # Leave CPU headroom so Windows & the Qt interface never stutter.
                cores = os.cpu_count() or 4
                torch.set_num_threads(max(1, min(4, cores // 2)))
            except Exception:
                pass
            from pocket_tts import TTSModel
            self.model = TTSModel.load_model(language=language)
        return self.model

    def download(self, req: dict) -> dict:
        model = self._load(req.get("language", "french"))
        prompts = req.get("voice_prompts") or ("estelle", "cosette", "fantine", "marius", "jean", "paul")
        for prompt in prompts:
            try:
                model.get_state_for_audio_prompt(prompt)
            except Exception:
                if prompt == "estelle":
                    raise
        return {}

    def synth(self, req: dict) -> dict:
        model = self._load(req.get("language", "french"))
        prompt = req["voice"]["prompt"]
        if not getattr(model, "has_voice_cloning", True):
            from pathlib import Path
            if Path(prompt).is_file():
                raise RuntimeError("Pocket nécessite les poids de clonage autorisés par Kyutai. "
                                   "Choisissez Qwen3-TTS Base (NVIDIA) ou installez les poids autorisés.")
        if prompt not in self.states:
            self.states[prompt] = model.get_state_for_audio_prompt(prompt)
        try:
            import torch
            ctx = torch.no_grad()
        except Exception:
            ctx = None
        if ctx is not None:
            with ctx:
                audio = model.generate_audio(self.states[prompt], req["text"])
        else:
            audio = model.generate_audio(self.states[prompt], req["text"])
        write_array(req["out"], audio, model.sample_rate)
        return {"sr": model.sample_rate}


class Kyutai:
    """Kyutai TTS 1.6B (English/French) — long narration on a graphics card."""

    DEFAULT_VOICES = (
        "unmute-prod-website/fabieng-enhanced-v2.wav",
        "unmute-prod-website/developpeuse-3.wav",
    )

    def __init__(self) -> None:
        self.model = None
        self.attributes: dict[str, object] = {}

    def _load(self):
        if self.model is None:
            import os
            os.environ.setdefault("NO_TORCH_COMPILE", "1")
            import torch
            if not torch.cuda.is_available():
                raise RuntimeError(
                    "CUDA est indisponible : Kyutai TTS nécessite une carte graphique NVIDIA compatible CUDA."
                )
            torch._dynamo.config.disable = True
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.allow_tf32 = True
            from moshi.models.loaders import CheckpointInfo
            from moshi.models.tts import DEFAULT_DSM_TTS_REPO, TTSModel
            info = CheckpointInfo.from_hf_repo(DEFAULT_DSM_TTS_REPO)
            self.model = TTSModel.from_checkpoint_info(info, n_q=32, temp=0.5, device="cuda")
        return self.model

    def _voice_attributes(self, prompt: str):
        if prompt not in self.attributes:
            import os
            model = self._load()
            from pathlib import Path
            voice_path = Path(prompt) if os.path.exists(prompt) else model.get_voice_path(prompt)
            self.attributes[prompt] = model.make_condition_attributes([voice_path], cfg_coef=2.0)
        return self.attributes[prompt]

    def download(self, req: dict) -> dict:
        model = self._load()
        for prompt in self.DEFAULT_VOICES:
            model.get_voice_path(prompt)
        return {}

    def synth(self, req: dict) -> dict:
        import numpy as np
        import torch
        model = self._load()
        entries = model.prepare_script([req["text"]], padding_between=1)
        attributes = self._voice_attributes(req["voice"]["prompt"])
        with torch.inference_mode():
            result = model.generate([entries], [attributes])
            pcms = []
            with model.mimi.streaming(1):
                for frame in result.frames[model.delay_steps:]:
                    pcm = model.mimi.decode(frame[:, 1:, :])
                    pcms.append(pcm[0, 0])
            if pcms:
                audio = torch.cat(pcms, dim=-1).clamp(-1.0, 1.0).float().cpu().numpy()
            else:
                audio = np.zeros(0, dtype=np.float32)
        write_array(req["out"], audio, model.mimi.sample_rate)
        return {"sr": model.mimi.sample_rate}


class QwenDesign:
    """Qwen3-TTS 1.7B VoiceDesign — create original voices from a text description."""

    MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    cancel_file = ""

    def __init__(self) -> None:
        self.model = None

    def _load(self):
        if self.model is None:
            import torch
            from qwen_tts import Qwen3TTSModel
            device = "cuda:0" if torch.cuda.is_available() else "cpu"
            dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
            from huggingface_hub import snapshot_download
            from huggingface_hub.errors import LocalEntryNotFoundError
            from pathlib import Path
            source = self.MODEL_ID
            try:
                local = Path(snapshot_download(source, local_files_only=True))
                if all((local / f).is_file() for f in (
                    "config.json", "model.safetensors", "speech_tokenizer/model.safetensors"
                )):
                    source = str(local)
            except LocalEntryNotFoundError:
                pass  # First installation downloads the model.
            self.model = Qwen3TTSModel.from_pretrained(
                source, device_map=device, dtype=dtype,
            )
            if torch.cuda.is_available():
                self._speed_up()
        return self.model

    def _speed_up(self) -> None:
        """Optional: any problem here leaves the library as it is."""
        try:
            import importlib.util
            from pathlib import Path
            spec = importlib.util.spec_from_file_location("qwen_fast", Path(__file__).with_name("qwen_fast.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.install(self.model.model.talker, self._abandoned)
            module.decode_in_pairs(self.model.model.speech_tokenizer)
        except Exception:
            traceback.print_exc(file=sys.stderr)

    def _abandoned(self) -> bool:
        """The program creates this file when nobody waits for the recording any more."""
        import os
        return bool(self.cancel_file) and os.path.exists(self.cancel_file)

    def download(self, _req: dict) -> dict:
        from huggingface_hub import snapshot_download
        for repo in (QwenDesign.MODEL_ID, QwenClone.MODEL_ID):
            snapshot_download(repo, allow_patterns=["*.json", "*.txt", "*.safetensors"])
        self._load()
        return {}

    def design(self, req: dict) -> dict:
        import torch
        model = self._load()
        text = req["text"]
        instruct = req["instruct"]
        language = req.get("language", "French")
        outs = req["outs"]
        # Same seed, prompt and number of variants: same voices.
        torch.manual_seed(int(req.get("seed", 0)))
        with torch.inference_mode():
            wavs, sr = model.generate_voice_design(
                text=[text] * len(outs), language=language, instruct=[instruct] * len(outs),
                max_new_tokens=min(2048, 100 + 2 * len(text)),
            )
        for out, wav in zip(outs, wavs):
            write_array(out, wav, int(sr))
        return {"sr": int(sr)}


class QwenClone(QwenDesign):
    """Clone a WAV reference locally using Qwen Base speaker embeddings (multi-voice cache in VRAM)."""
    MODEL_ID = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"

    def __init__(self) -> None:
        super().__init__()
        self._prompts: dict[tuple[str, int], object] = {}

    def _prompt(self, reference: str):
        from pathlib import Path
        path = Path(reference)
        key = (str(path), path.stat().st_mtime_ns)
        if key not in self._prompts:
            self._prompts[key] = self._load().create_voice_clone_prompt(
                ref_audio=str(path), x_vector_only_mode=True)
        return self._prompts[key]

    def synth(self, req: dict) -> dict:
        return self.synth_batch({**req, "items": [req]})

    def synth_batch(self, req: dict) -> dict:
        """Several passages (and voices) at once: far faster than one by one on a graphics card."""
        import torch
        model = self._load()
        items = req["items"]
        self.cancel_file = req.get("cancel", "")
        texts = [unicodedata.normalize("NFC", item["text"]) for item in items]
        # 12.5 sound codes per second of speech, about one per character. Now and then a passage
        # never ends: without a limit it blocks its whole group for minutes.
        limit = min(2048, int(40 + 1.7 * max(len(t) for t in texts)))
        try:
            with torch.inference_mode():
                prompts = [p for item in items for p in self._prompt(item["voice"]["prompt"])]
                wavs, sr = model.generate_voice_clone(
                    text=texts, language=req.get("language", "French"),
                    voice_clone_prompt=prompts, max_new_tokens=limit)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            raise
        endless = []
        for item, wav in zip(items, wavs):
            write_array(item["out"], wav, int(sr))
            if len(wav) / sr >= (limit - 2) / 12.5:
                endless.append(item)
        if endless and not req.get("again"):
            self.synth_batch({**req, "items": endless, "again": True})
        return {"sr": int(sr)}


ADAPTERS = {"qwen_clone": QwenClone, "selftest": SelfTest, "pocket": Pocket, "kyutai": Kyutai, "qwen_design": QwenDesign}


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
    try:
        faulthandler.enable(sys.stderr)      # leaves a trace in the log if a library crashes
    except (OSError, ValueError, RuntimeError):
        pass
    adapter = ADAPTERS[engine_name]()
    loading = [0.0]
    if hasattr(adapter, "_load"):
        load = adapter._load

        def timed_load(*args):
            began = time.monotonic()
            try:
                return load(*args)
            finally:
                loading[0] += time.monotonic() - began
        adapter._load = timed_load
    for line in sys.stdin:
        if not line.strip():
            continue
        loading[0] = 0.0
        try:
            req = json.loads(line)
            if isinstance(req.get("text"), str):
                req["text"] = unicodedata.normalize("NFC", req["text"])
            op = req.get("op")
            if op == "ping":
                reply = {}
            elif op in ("synth", "synth_batch", "design", "download"):
                reply = getattr(adapter, op)(req)
            else:
                raise ValueError(f"opération inconnue : {op}")
            reply["ok"] = True
            reply["loading"] = round(loading[0], 2)      # not part of the recording speed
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
