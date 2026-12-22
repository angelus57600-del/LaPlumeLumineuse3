"""Engines that run in their own package folder and process (see engine_worker.py).

Two folders exist in %LOCALAPPDATA%/LaPlumeLumineuse/engines:
- « gpu »: Qwen3-TTS and Kyutai TTS, with the CUDA build of PyTorch;
- « cpu »: Pocket TTS, with the processor build of PyTorch.
Their libraries never mix with the program's (which keeps Chatterbox working).
"""
from __future__ import annotations

import atexit
import functools
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from laplume.storage import paths

from .base import (Audio, Engine, EngineError, SynthRequest, decode_audio_file, finish_audio,
                   remove_quietly, smooth_audio, temp_audio_path, time_stretch, trim_silence)

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
WORKER_FLAGS = NO_WINDOW | BELOW_NORMAL
MARKER = ".laplume_ready"


@dataclass
class EnvSpec:
    """One isolated package folder."""

    name: str
    packages: list[str]
    index_url: str = ""
    size_label: str = ""
    engines: list[str] = field(default_factory=list)
    min_free_gb: float = 1.5


ENVIRONMENTS: dict[str, EnvSpec] = {
    # The "+cu126" local version exists only on the PyTorch index: the CUDA build is guaranteed.
    "gpu": EnvSpec("gpu", ["moshi", "torch==2.9.1+cu126", "torchaudio==2.9.1+cu126"],
                   "https://download.pytorch.org/whl/cu126", "environ 2 Go, plus les modèles", ["kyutai"],
                   min_free_gb=8.0),
    # On Windows, the PyPI build of PyTorch is the processor-only one.
    "cpu": EnvSpec("cpu", ["pocket-tts", "torch", "tokenizers==0.22.2"], "", "environ 400 Mo", ["pocket"], min_free_gb=1.5),
    # Qwen3-TTS VoiceDesign: original voice creation from text description (CUDA accelerated).
    "qwen": EnvSpec("qwen", ["qwen-tts", "torch==2.9.1+cu126", "torchaudio==2.9.1+cu126"],
                    "https://download.pytorch.org/whl/cu126", "environ 3,5 Go (Qwen3-TTS VoiceDesign)",
                    ["qwen_design"], min_free_gb=6.0),
}


@functools.lru_cache(maxsize=1)
def has_nvidia_gpu() -> bool:
    """True when an NVIDIA graphics card is present (cached for the session)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        return subprocess.run([exe, "-L"], capture_output=True, timeout=10, creationflags=NO_WINDOW).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def python_exe() -> str:
    """Console Python (python.exe on Windows, sys.executable or python3 on Unix)."""
    if sys.platform != "win32":
        if not getattr(sys, "frozen", False):
            return sys.executable
        return shutil.which("python3") or shutil.which("python") or sys.executable
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def env_dir(env: str) -> Path:
    """Folder of an isolated environment."""
    return paths.ENGINES_DIR / env


ENV_SENTINELS: dict[str, tuple[str, ...]] = {
    "cpu": ("pocket_tts", "__init__.py"),
    "gpu": ("moshi", "__init__.py"),
    "qwen": ("qwen_tts", "__init__.py"),
}


def env_ready(env: str) -> bool:
    """True once the environment was installed successfully and its package is readable."""
    root = env_dir(env)
    if not (root / MARKER).exists():
        return False
    sentinel = ENV_SENTINELS.get(env)
    if not sentinel:
        return True
    target = root.joinpath(*sentinel)
    try:
        return target.is_file() and os.access(target, os.R_OK)
    except OSError:
        return False


def worker_script() -> str:
    """Path of engine_worker.py (shipped as a plain file next to this module)."""
    return str(Path(__file__).with_name("engine_worker.py"))


class WorkerClient:
    """A long-lived worker process for one engine (models stay loaded)."""

    _all: list["WorkerClient"] = []

    def __init__(self, engine: str, env: str) -> None:
        self.engine, self.env = engine, env
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._log = None
        WorkerClient._all.append(self)

    def _start(self) -> None:
        # Keep reading engines (qwen_clone, kyutai, pocket) alive in memory together so
        # multi-character narration never stops and reloads models between paragraphs.
        if self.engine == "qwen_design":
            self.close_unused(keep_engine=self.engine)
        else:
            # The voice-creation model is only used in the Studio: give its graphics memory back.
            for client in self._all:
                if client.engine == "qwen_design":
                    client.close_if_idle()
        paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        paths.HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._log = open(paths.LOGS_DIR / f"moteur_{self.engine}.log", "a", encoding="utf-8")
        hf_cache = str(paths.HF_CACHE_DIR)
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
               "HF_HOME": hf_cache, "HF_HUB_CACHE": hf_cache,
               "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        self._process = subprocess.Popen(
            [python_exe(), "-u", worker_script(), "--env", str(env_dir(self.env)), "--engine", self.engine],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log, text=True, encoding="utf-8",
            env=env, creationflags=WORKER_FLAGS, cwd=str(paths.PROGRAM_DIR))

    def request(self, payload: dict) -> dict:
        """Send one request and wait for its reply (one request at a time)."""
        with self._lock:
            if self._process is None or self._process.poll() is not None:
                self._start()
            try:
                self._process.stdin.write(json.dumps(payload, ensure_ascii=True) + "\n")
                self._process.stdin.flush()
                reply = self._read_reply()
            except OSError as exc:
                self._process = None
                raise EngineError(f"Le moteur {self.engine} s'est arrêté : {exc}") from exc
            if not reply.get("ok"):
                raise EngineError(reply.get("error", "erreur inconnue"))
            return reply

    def _read_reply(self) -> dict:
        """Next JSON reply; stray lines printed by libraries are skipped."""
        while True:
            line = self._process.stdout.readline()
            if not line:
                self._process = None
                raise EngineError(f"Le moteur {self.engine} s'est arrêté (voir logs/moteur_{self.engine}.log).")
            line = line.strip()
            if line.startswith("{"):
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if "ok" in reply:
                    return reply

    def close(self) -> None:
        """Stop the worker process."""
        if self._process and self._process.poll() is None:
            try:
                self._process.stdin.close()
                self._process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                self._process.kill()
        self._process = None
        if self._log:
            self._log.close()
            self._log = None

    def close_if_idle(self) -> None:
        """Stop the worker unless it is answering a request."""
        if self._process is not None and self._lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._lock.release()

    @classmethod
    def close_unused(cls, keep_engine: str = "") -> None:
        """Stop running workers other than *keep_engine* to free GPU VRAM and RAM."""
        for client in cls._all:
            if client.engine != keep_engine:
                client.close_if_idle()

    @classmethod
    def close_all(cls) -> None:
        """Called when the program exits."""
        for client in cls._all:
            client.close()


atexit.register(WorkerClient.close_all)


class IsolatedEngine(Engine):
    """Engine whose synthesis runs in a worker process."""

    env = ""
    language = "French"
    speed_after = True

    def __init__(self) -> None:
        self.client = WorkerClient(self.name, self.env)

    @property
    def install_size(self) -> str:
        """Download size shown before installing."""
        return ENVIRONMENTS[self.env].size_label

    def disk_space_error(self) -> str:
        """Return a readable error if the target drive lacks space for this engine."""
        spec = ENVIRONMENTS[self.env]
        target = env_dir(self.env)
        target.parent.mkdir(parents=True, exist_ok=True)
        free_gb = shutil.disk_usage(target.parent).free / (1024 ** 3)
        if free_gb < spec.min_free_gb:
            drive = target.drive or str(target.parent)
            return (f"Espace disque insuffisant sur {drive} : {free_gb:.1f} Go libres "
                    f"(environ {spec.min_free_gb:.0f} Go requis pour {self.label}).\n"
                    "Libérez de l'espace ou utilisez les voix Piper hors connexion déjà incluses.")
        return ""

    def available(self) -> bool:
        return env_ready(self.env)

    def unavailable_reason(self) -> str:
        return f"Le moteur {self.label} n'est pas encore installé ({ENVIRONMENTS[self.env].size_label})."

    def install_commands(self) -> list[list[str]]:
        """Ensure build tools, pip into the engine folder, then download the models."""
        self.client.close()
        spec = ENVIRONMENTS[self.env]
        target = str(env_dir(self.env))
        # Embedded Python on Windows ignores PYTHONPATH (used by pip build isolation),
        # so ensure setuptools/wheel are in site-packages and disable build isolation.
        ensure_build = [python_exe(), "-m", "pip", "install", "--quiet",
                        "--no-warn-script-location", "setuptools", "wheel"]
        pip = [python_exe(), "-m", "pip", "install", "--target", target, "--upgrade",
               "--no-build-isolation", "--no-cache-dir", "--no-warn-script-location",
               "--progress-bar", "off", *spec.packages]
        if spec.index_url:
            pip += ["--extra-index-url", spec.index_url]
        download = [python_exe(), "-u", worker_script(), "--env", target, "--engine", self.name, "--download"]
        return [ensure_build, pip, download]

    def mark_installed(self) -> None:
        """Written by the install dialog after every command succeeded."""
        (env_dir(self.env) / MARKER).write_text("ok", encoding="utf-8")

    def payload(self, voice: dict, request: SynthRequest) -> dict:
        """Engine-specific request fields."""
        return {"voice": voice, "language": self.language}

    def synthesize(self, voice: dict, request: SynthRequest) -> Audio:
        if not self.available():
            raise EngineError(self.unavailable_reason())
        out = temp_audio_path(".wav")
        try:
            self._ask({"op": "synth", "text": request.text, "out": out, **self.payload(voice, request)})
            audio, sr = decode_audio_file(out)
        finally:
            remove_quietly(out)
        return self._finish(audio, sr, request)

    def _ask(self, payload: dict) -> dict:
        reply = self.client.request(payload)
        self.loading_seconds += float(reply.get("loading", 0.0))
        return reply

    def _finish(self, audio, sr: int, request: SynthRequest) -> Audio:
        audio = trim_silence(audio, sr)
        audio = time_stretch(audio, sr, self.clamp_speed(request.speed))
        return finish_audio(smooth_audio(audio, sr), request.volume), sr
