"""Load the chosen voice in the background (at start-up and when it changes),
so that pressing « Lire » no longer waits for the model to load."""
from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal

from .base import EngineError, SynthRequest, get_engine

log = logging.getLogger(__name__)


class VoicePreloader(QThread):
    """Warm one voice up; reports through signals only."""

    status = Signal(str)

    def __init__(self, voice: dict) -> None:
        super().__init__()
        self.voice = voice

    def run(self) -> None:
        engine = get_engine(self.voice.get("engine", ""))
        if not engine or not engine.available() or engine.online:
            return                                    # online voices need no loading
        name = self.voice.get("name", "").split(" — ")[0]
        self.status.emit(f"Préparation de la voix {name}…")
        try:
            if hasattr(engine, "client"):             # isolated engine: load its model with a word
                engine.synthesize(self.voice, SynthRequest("Bonjour."))
            else:
                engine.warm_up(self.voice)
            self.status.emit(f"Voix {name} prête.")
        except EngineError as exc:
            self.status.emit(str(exc))
        except Exception as exc:
            log.warning("Préchargement de la voix impossible : %s", exc)
            self.status.emit("")
