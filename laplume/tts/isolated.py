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
                   remove_quietly, smooth_audio, temp_audio_path, trim_silence)

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MARKER = ".laplume_ready"


@dataclass
class EnvSpec:
    """One isolated package folder."""

    name: str
    packages: list[str]
    index_url: str = ""
    size_label: str = ""
    engines: list[str] = field(default_factory=list)


ENVIRONMENTS: dict[str, EnvSpec] = {
    # The "+cu126" local version exists only on the PyTorch index: the CUDA build is guaranteed.
    "gpu": EnvSpec("gpu", ["moshi", "torch==2.9.1+cu126", "torchaudio==2.9.1+cu126"],
                   "https://download.pytorch.org/whl/cu126", "environ 2 Go, plus les modèles", ["kyutai"]),
    "clone": EnvSpec("clone", ["chatterbox-tts==0.1.7", "torch==2.6.0+cu126", "torchaudio==2.6.0+cu126"],
                     "https://download.pytorch.org/whl/cu126", "environ 2,5 Go", ["clone"]),
    # On Windows, the PyPI build of PyTorch is the processor-only one.
    "cpu": EnvSpec("cpu", ["pocket-tts", "torch"], "", "environ 400 Mo", ["pocket"]),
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
    """Console Python (python.exe next to pythonw.exe when started without a console)."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if console.exists() else exe)


def env_dir(env: str) -> Path:
    """Folder of an isolated environment."""
    return paths.ENGINES_DIR / env


def env_ready(env: str) -> bool:
    """True once the environment was installed successfully."""
    return (env_dir(env) / MARKER).exists()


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
        paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        self._log = open(paths.LOGS_DIR / f"moteur_{self.engine}.log", "a", encoding="utf-8")
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        self._process = subprocess.Popen(
            [python_exe(), "-u", worker_script(), "--env", str(env_dir(self.env)), "--engine", self.engine],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log, text=True, encoding="utf-8",
            env=env, creationflags=NO_WINDOW, cwd=str(paths.PROGRAM_DIR))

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
    def __init__(self) -> None:
        self.client = WorkerClient(self.name, self.env)

    @property
    def install_size(self) -> str:
        """Download size shown before installing."""
        return ENVIRONMENTS[self.env].size_label

    def available(self) -> bool:
        return env_ready(self.env)

    def unavailable_reason(self) -> str:
        return f"Le moteur {self.label} n'est pas encore installé ({ENVIRONMENTS[self.env].size_label})."

    def install_commands(self) -> list[list[str]]:
        """pip into the engine folder, then download the models."""
        spec = ENVIRONMENTS[self.env]
        target = str(env_dir(self.env))
        pip = [python_exe(), "-m", "pip", "install", "--target", target, "--upgrade",
               "--no-warn-script-location", "--progress-bar", "off", *spec.packages]
        if spec.index_url:
            pip += ["--extra-index-url", spec.index_url]
        download = [python_exe(), "-u", worker_script(), "--env", target, "--engine", self.name, "--download"]
        return [pip, download]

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
            self.client.request({"op": "synth", "text": request.text, "out": out, **self.payload(voice, request)})
            audio, sr = decode_audio_file(out)
        finally:
            remove_quietly(out)
        audio = trim_silence(audio, sr)
        return finish_audio(smooth_audio(audio, sr), request.volume), sr
