"""Audio output.

``AudioPlayer`` plays one clip at a time on the chosen output device and can
be interrupted. The ``AmbienceLayer`` protocol is the extension point for a
future background sound (rain, fire…): the v2 « Ambiance sonore » menu played
nothing and was removed; a real implementation only has to provide these
three methods and be passed to :class:`AudioPlayer`.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Protocol

import numpy as np

from .base import EngineError
from .emergency import register

log = logging.getLogger(__name__)

_output_device: str = ""        # device name chosen in the settings ("" = Windows default)


class AmbienceLayer(Protocol):
    """Future background sound mixed under the voice (not implemented yet)."""

    def start(self, name: str) -> None:
        """Start the ambience called *name*."""

    def set_volume(self, volume: float) -> None:
        """Change the ambience volume (0..1)."""

    def stop(self) -> None:
        """Stop the ambience."""


def output_devices() -> list[str]:
    """Names of the output devices (one entry per device, MME list)."""
    try:
        import sounddevice as sd
        mme = next((i for i, api in enumerate(sd.query_hostapis()) if api["name"] == "MME"), None)
        names = []
        for device in sd.query_devices():
            if device["max_output_channels"] > 0 and (mme is None or device["hostapi"] == mme):
                if device["name"] not in names and "Mappeur" not in device["name"] and "Mapper" not in device["name"]:
                    names.append(device["name"])
        return names
    except Exception as exc:
        log.warning("Liste des sorties audio indisponible : %s", exc)
        return []


def set_output_device(name: str) -> None:
    """Choose where sound goes ("" = Windows default device)."""
    global _output_device
    _output_device = name or ""


def current_output_name() -> str:
    """Name of the device that will actually play the sound."""
    if _output_device:
        return _output_device
    try:
        import sounddevice as sd
        return sd.query_devices(kind="output")["name"]
    except Exception:
        return "sortie par défaut"


def _device_index() -> int | None:
    if not _output_device:
        return None
    import sounddevice as sd
    for index, device in enumerate(sd.query_devices()):
        if device["name"] == _output_device and device["max_output_channels"] > 0:
            return index
    return None                  # device unplugged: fall back to the default one


class AudioPlayer:
    """Blocking playback through a persistent sounddevice stream (zero gap between clips)."""

    BLOCK_SECONDS = 0.05

    def __init__(self, ambience: AmbienceLayer | None = None) -> None:
        self.ambience = ambience
        self._stop = threading.Event()
        self._stream = None
        self._stream_sr = 0
        self._stream_dev: int | None = None
        self._lock = threading.Lock()
        register(self)

    def _ensure_stream(self, sample_rate: int):
        import sounddevice as sd
        dev = _device_index()
        if self._stream is not None and self._stream.active and self._stream_sr == sample_rate and self._stream_dev == dev:
            return self._stream
        self.close()
        stream = sd.OutputStream(samplerate=sample_rate, channels=1, dtype="float32", device=dev)
        stream.start()
        self._stream, self._stream_sr, self._stream_dev = stream, sample_rate, dev
        return stream

    def write_block(self, audio: np.ndarray, sample_rate: int) -> None:
        """Write one preview block, keeping the output stream open across FX changes."""
        stream = self._ensure_stream(sample_rate)
        stream.write(np.ascontiguousarray(audio, dtype=np.float32).reshape(-1, 1))

    def play(self, audio: np.ndarray, sample_rate: int) -> float:
        """Play *audio* seamlessly on the persistent stream; returns fraction played (0.0..1.0)."""
        if audio is None or len(audio) == 0:
            return 1.0
        self._stop.clear()
        data = np.ascontiguousarray(audio, dtype=np.float32).reshape(-1, 1)
        total = len(data)
        block = max(256, int(sample_rate * self.BLOCK_SECONDS))
        start, failures = 0, 0
        while start < total:
            if self._stop.is_set():
                self.close()
                return start / total
            try:
                self._ensure_stream(sample_rate).write(data[start:start + block])
                start += block
                failures = 0
            except Exception as exc:
                self.close()
                if self._stop.is_set():
                    return start / total
                # Reopen the output and carry on: skipping the clip would race through the book in silence.
                failures += 1
                log.warning("Lecture audio impossible (essai %d) : %s", failures, exc)
                if failures >= 3:
                    raise EngineError("La sortie audio ne répond pas. Vérifiez le casque ou les haut-parleurs, "
                                      "puis relancez la lecture.") from exc
                time.sleep(0.3)
        return 1.0

    def stop(self) -> None:
        """Interrupt the current clip immediately."""
        self._stop.set()

    def close(self) -> None:
        """Close the underlying audio stream cleanly."""
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception:
                pass
