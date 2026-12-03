"""« Tester la voix » — plays a short sentence, can be cancelled."""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

from .base import EngineError, SynthRequest, get_engine
from .player import AudioPlayer, current_output_name

TEST_SENTENCE = "Bonjour, voici la voix qui lira vos livres dans La Plume Lumineuse."


class VoiceTestWorker(QThread):
    """Synthesise and play the test sentence in the background."""

    done = Signal(str)
    failed = Signal(str)
    status = Signal(str)

    def __init__(self, voice: dict, speed: float = 1.0, volume: float = 0.95, text: str | None = None) -> None:
        super().__init__()
        self.voice = voice
        self.speed = float(speed)
        self.volume = float(volume)
        self.text = (text or "").strip() or TEST_SENTENCE
        self._stop = threading.Event()
        self._player = AudioPlayer()

    def cancel(self) -> None:
        """Stop synthesis/playback as soon as possible."""
        self._stop.set()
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
            self.status.emit("Test de la voix…")
        try:
            audio, sr = engine.synthesize(self.voice, SynthRequest(
                self.text, speed=self.speed, volume=self.volume, stop=self._stop))
            if self._stop.is_set():
                self.done.emit("Test annulé.")
                return
            self._player.play(audio, sr)
            self.done.emit("Test annulé." if self._stop.is_set() else
                           f"Test terminé : {self.voice.get('name', '')}. Son envoyé vers : {current_output_name()}")
        except EngineError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            self.failed.emit(f"Erreur de voix : {exc}")
