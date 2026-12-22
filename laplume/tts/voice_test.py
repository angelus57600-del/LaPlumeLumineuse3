"""« Tester la voix » — plays a rich story passage in a live-adjustable loop with instant FX switching."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import numpy as np
from PySide6.QtCore import QThread, Signal

from .base import EngineError, SynthRequest, finish_audio, get_engine
from .emergency import register
from .player import AudioPlayer, current_output_name
from .voice_fx import postprocess_audio

TEST_SENTENCE = (
    "La pluie tambourinait doucement contre les vitres de la vieille librairie. "
    "À l'intérieur, une odeur de papier ancien et de chocolat chaud flottait dans l'air. "
    "Es-tu certain que cette carte mène vraiment jusqu'à la tour de verre ? "
    "Regarde ce symbole gravé dans la pierre : l'aventure ne fait que commencer !"
)


_RETIRED: set[QThread] = set()


def retire(worker: "VoiceTestWorker | None") -> None:
    """Cancel a test nobody listens to any more.

    A slow engine only notices once its passage is finished: the thread stays
    referenced until then (destroying a running QThread crashes the program).
    """
    if worker is None:
        return
    for signal in (worker.done, worker.failed, worker.status):
        try:
            signal.disconnect()
        except (RuntimeError, TypeError):
            pass
    worker.cancel()
    if worker.isRunning() and not worker.wait(300):
        _RETIRED.add(worker)
        worker.finished.connect(lambda: _RETIRED.discard(worker))
        if worker.isFinished():
            _RETIRED.discard(worker)


class VoiceTestWorker(QThread):
    """Synthesise and play the test passage in the background (single-shot or instant-switch loop)."""

    done = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, voice: dict, speed: float = 1.0, volume: float = 0.95,
                 text: str | None = None, voice_fx: dict | None = None,
                 humanize: str = "off", loop: bool = False,
                 fx_provider: Callable[[], tuple[dict | None, str]] | None = None,
                 harmonize: bool = False) -> None:
        super().__init__()
        self.voice = voice
        self.speed = float(speed)
        self.volume = float(volume)
        self.text = (text or "").strip() or TEST_SENTENCE
        self.voice_fx = voice_fx if voice_fx is not None else voice.get("studio_fx")
        self.humanize = humanize or "off"
        self.loop = bool(loop)
        self.harmonize = bool(harmonize)
        self._fx_provider = fx_provider
        self._fx_lock = threading.Lock()
        self._stop = threading.Event()
        self._reapply = threading.Event()
        self._player = AudioPlayer()
        register(self)

    def update_fx(self, voice_fx: dict | None, humanize: str | None = None) -> None:
        """Update post-processing parameters and immediately switch mid-playback."""
        with self._fx_lock:
            self.voice_fx = dict(voice_fx) if isinstance(voice_fx, dict) else voice_fx
            if humanize is not None:
                self.humanize = humanize or "off"
        self.notify_fx_changed()

    def notify_fx_changed(self) -> None:
        """Request a replacement without interrupting the current stream."""
        if not self._stop.is_set() and self.loop:
            self._reapply.set()

    def _current_fx(self) -> tuple[dict | None, str]:
        if self._fx_provider is not None:
            try:
                return self._fx_provider()
            except Exception:
                pass
        with self._fx_lock:
            return self.voice_fx, self.humanize

    def cancel(self) -> None:
        """Stop synthesis/playback as soon as possible."""
        self._stop.set()
        self._reapply.clear()
        self._player.stop()

    def stop(self) -> None:
        """Alias for :meth:`cancel`."""
        self.cancel()

    def run(self) -> None:
        engine = get_engine(self.voice.get("engine", ""))
        if not engine or not engine.available():
            self.failed.emit(engine.unavailable_reason() if engine else "Moteur inconnu.")
            return
        if engine.slow:
            self.status.emit("Préparation de la voix clonée… (1 à 3 min sur processeur, la première fois)")
        else:
            self.status.emit("Préparation du test vocal…")
        try:
            fx0, hum0 = self._current_fx()
            raw_audio, raw_sr = engine.synthesize(self.voice, SynthRequest(
                self.text, speed=self.speed, volume=1.0, voice_fx=fx0,
                humanize=hum0, stop=self._stop))
            if self._stop.is_set():
                self.done.emit("Test arrêté.")
                return
            if self.loop:
                self.status.emit("Lecture en boucle — bougez les curseurs pour entendre le changement instantanément.")
                self._play_loop(raw_audio, raw_sr)
            else:
                audio = self._render(raw_audio, raw_sr)
                if not self._stop.is_set():
                    self._player.play(audio, raw_sr)
            self.done.emit("Test arrêté." if self._stop.is_set() else
                           f"Test terminé : {self.voice.get('name', '')}. Son envoyé vers : {current_output_name()}")
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Erreur de voix : {exc}")
        finally:
            self._player.close()

    def _render(self, raw, sr):
        fx, humanize = self._current_fx()
        audio, _ = postprocess_audio(raw.copy(), sr, fx, humanize, self.text, self.harmonize)
        if not len(audio):
            raise EngineError("La synthèse n’a produit aucun son.")
        return finish_audio(audio, self.volume).reshape(-1)

    def _play_loop(self, raw, sr):
        """Keep playing while a replacement is rendered. Crossfade at equal progress."""
        self._reapply.clear()
        audio = self._render(raw, sr)
        block = max(128, int(sr * .025))
        offset = 0
        pending = None
        with ThreadPoolExecutor(max_workers=1) as renderer:
            while not self._stop.is_set():
                if offset >= len(audio):
                    offset = 0
                    if self._stop.wait(.35):
                        return
                if pending is not None and pending.done():
                    updated = pending.result()
                    pending = None
                    pos = int(offset * len(updated) / len(audio))
                    n = min(int(.012 * sr), len(audio) - offset, len(updated) - pos)
                    if n:
                        fade = np.linspace(0, 1, n, dtype=np.float32)
                        transition = audio[offset:offset+n] * (1-fade) + updated[pos:pos+n] * fade
                        self._player.write_block(transition, sr)
                        pos += n
                    audio, offset = updated, pos
                    continue
                if pending is None and self._reapply.is_set():
                    self._reapply.clear()
                    pending = renderer.submit(self._render, raw, sr)
                self._player.write_block(audio[offset:offset+block], sr)
                offset += block
