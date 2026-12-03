"""Record or import a personal voice sample (10-20 s WAV) for Kyutai GPU cloning."""
from __future__ import annotations

import re
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QWidget)

from laplume.storage import paths
from laplume.tts.player import AudioPlayer

from .base import Dialog

SAMPLE_RATE = 24000
SAMPLE_PROMPT = (
    "« Bonjour ! Voici ma voix pour La Plume Lumineuse. Je lis ce passage calmement, "
    "avec une intonation naturelle, pendant dix à vingt secondes afin de créer une voix fidèle. »"
)


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\- ]", "", name).strip() or "ma_voix"


class VoiceRecorderDialog(Dialog):
    """Microphone recorder + audio file importer producing a mono 24 kHz WAV."""

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(
            parent,
            "Enregistrer ma voix (GPU NVIDIA)",
            "Enregistrez 10 à 20 secondes au micro ou importez un extrait audio propre (sans bruit de fond).",
            width=560,
        )
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._audio: np.ndarray | None = None
        self._stream = None
        self._elapsed = 0.0
        self._player = AudioPlayer()
        self.voice_data: dict | None = None

        form = QFormLayout()
        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("Ex. Ma voix, Voix de Marie…")
        self.combo_gender = QComboBox()
        self.combo_gender.addItems(["femme", "homme", "neutre"])
        form.addRow("Nom de la voix :", self.edit_name)
        form.addRow("Genre :", self.combo_gender)
        self.body.addLayout(form)

        prompt_lbl = QLabel(SAMPLE_PROMPT)
        prompt_lbl.setWordWrap(True)
        prompt_lbl.setObjectName("Muted")
        self.body.addWidget(prompt_lbl)

        controls = QHBoxLayout()
        self.btn_record = QPushButton("Enregistrer au micro")
        self.btn_record.setObjectName("Primary")
        self.btn_record.clicked.connect(self._toggle_record)
        self.btn_import = QPushButton("Importer un audio…")
        self.btn_import.clicked.connect(self._import_audio)
        self.btn_listen = QPushButton("Écouter")
        self.btn_listen.setEnabled(False)
        self.btn_listen.clicked.connect(self._listen)
        controls.addWidget(self.btn_record)
        controls.addWidget(self.btn_import)
        controls.addWidget(self.btn_listen)
        self.body.addLayout(controls)

        self.status_label = QLabel("Aucun enregistrement pour l'instant (visez 10 à 20 secondes).")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setObjectName("Muted")
        self.body.addWidget(self.status_label)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

        buttons = self.add_buttons(QDialogButtonBox.Save | QDialogButtonBox.Cancel, ok_text="Enregistrer la voix")
        self._save_btn = buttons.button(QDialogButtonBox.Save)
        self._save_btn.setEnabled(False)

    def _toggle_record(self) -> None:
        if self._stream is not None:
            self._stop_recording()
            return
        self._player.stop()
        try:
            import sounddevice as sd
        except Exception as exc:
            QMessageBox.warning(self, "Micro indisponible", f"Module audio indisponible : {exc}")
            return
        with self._lock:
            self._chunks.clear()
        self._audio = None
        self._elapsed = 0.0

        def callback(indata, _frames, _time_info, _status) -> None:
            with self._lock:
                self._chunks.append(indata[:, 0].copy())

        try:
            self._stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=callback)
            self._stream.start()
        except Exception as exc:
            self._stream = None
            QMessageBox.warning(self, "Micro indisponible", f"Impossible d'ouvrir le microphone :\n{exc}")
            return
        self.btn_record.setText("Arrêter l'enregistrement")
        self.btn_import.setEnabled(False)
        self.btn_listen.setEnabled(False)
        self._save_btn.setEnabled(False)
        self._timer.start()

    def _stop_recording(self) -> None:
        self._timer.stop()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        with self._lock:
            audio = np.concatenate(self._chunks) if self._chunks else np.zeros(0, dtype=np.float32)
            self._chunks.clear()
        self._set_audio(audio, SAMPLE_RATE)
        self.btn_record.setText("Enregistrer au micro")
        self.btn_import.setEnabled(True)

    def _tick(self) -> None:
        self._elapsed += 0.2
        self.status_label.setText(f"Enregistrement en cours… {self._elapsed:.1f} s (visez 10 à 20 s)")

    def _import_audio(self) -> None:
        self._player.stop()
        path, _ = QFileDialog.getOpenFileName(
            self, "Importer un extrait vocal", "", "Audio (*.wav *.mp3 *.flac *.ogg)"
        )
        if not path:
            return
        try:
            import soundfile as sf
            audio, sr = sf.read(path, dtype="float32", always_2d=False)
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            self._set_audio(audio, int(sr))
        except Exception as exc:
            QMessageBox.warning(self, "Import impossible", f"Impossible de lire ce fichier audio :\n{exc}")

    def _set_audio(self, audio: np.ndarray, sr: int) -> None:
        if sr != SAMPLE_RATE and len(audio) > 0:
            duration = len(audio) / sr
            x_old = np.linspace(0.0, 1.0, len(audio), endpoint=False)
            x_new = np.linspace(0.0, 1.0, max(1, int(round(duration * SAMPLE_RATE))), endpoint=False)
            audio = np.interp(x_new, x_old, audio).astype(np.float32)
        self._audio = audio
        secs = len(audio) / SAMPLE_RATE
        has_audio = secs >= 2.0
        self.btn_listen.setEnabled(secs > 0.2)
        self._save_btn.setEnabled(has_audio)
        if secs < 2.0:
            self.status_label.setText(f"Extrait trop court ({secs:.1f} s) — enregistrez au moins 3 secondes.")
        else:
            self.status_label.setText(f"Extrait prêt : {secs:.1f} s (mono {SAMPLE_RATE} Hz).")

    def _listen(self) -> None:
        if self._audio is None or len(self._audio) == 0:
            return
        self._player.stop()
        threading.Thread(target=self._player.play, args=(self._audio, SAMPLE_RATE), daemon=True).start()

    def accept(self) -> None:
        if self._stream is not None:
            self._stop_recording()
        self._player.stop()
        name = self.edit_name.text().strip()
        if not name:
            QMessageBox.information(self, "Nom manquant", "Saisissez un nom pour cette voix.")
            self.edit_name.setFocus()
            return
        if self._audio is None or len(self._audio) < SAMPLE_RATE * 2:
            QMessageBox.information(self, "Extrait trop court", "Enregistrez ou importez au moins 3 secondes d'audio.")
            return
        import soundfile as sf
        paths.RECORDED_VOICES_DIR.mkdir(parents=True, exist_ok=True)
        slug = _safe_name(name).replace(" ", "_")
        dest = paths.RECORDED_VOICES_DIR / f"{slug}.wav"
        peak = float(np.max(np.abs(self._audio)))
        audio = self._audio / peak * 0.9 if peak > 0.01 else self._audio
        sf.write(str(dest), audio, SAMPLE_RATE, subtype="PCM_16")
        self.voice_data = {
            "id": f"CLONE::{slug}",
            "name": name,
            "engine": "clone",
            "language": "fr",
            "gender": self.combo_gender.currentText(),
            "speaker_wav": paths.to_portable(dest),
            "is_custom": True,
        }
        super().accept()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._stream is not None:
            self._stop_recording()
        self._player.stop()
        super().closeEvent(event)
