"""« Enregistrer ma voix au micro » : 15–30 s WAV recorder + WAV/MP3 reference converter for Pocket/Kyutai TTS."""
from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QWidget,
)

from laplume.storage import paths
from laplume.storage.config import Config
from laplume.tts.base import trim_silence
from laplume.tts.loopback import LoopbackStream, output_sources
from laplume.tts.player import AudioPlayer

from laplume.ui.widgets.clone_engine_combo import CloneEngineCombo

from .base import Dialog

log = logging.getLogger(__name__)

RECORD_SR = 24000
SAMPLE_SCRIPT = (
    "« La pluie tambourinait doucement contre les vitres de la vieille librairie. "
    "À l'intérieur, une odeur de papier ancien et de chocolat chaud flottait dans l'air. "
    "Je prends le temps de lire calmement, avec une voix naturelle et posée, "
    "pour que mon timbre soit fidèlement capturé pendant quinze à trente secondes. »"
)
GENDERS = ["homme", "femme", "ado / jeune", "enfant", "neutre"]


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\- ]", "", name).strip() or "ma_voix"


def convert_to_reference_wav(source: Path, dest_wav: Path) -> Path:
    """Convert any audio file (.wav, .mp3, .flac, .ogg) into a clean mono 16-bit WAV for Pocket/Kyutai."""
    import soundfile as sf

    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        audio, sr = sf.read(str(source), dtype="float32", always_2d=False)
    except Exception:
        from pydub import AudioSegment
        seg = AudioSegment.from_file(str(source)).set_channels(1)
        sr = int(seg.frame_rate)
        samples = np.array(seg.get_array_of_samples(), dtype=np.float32)
        max_val = float(1 << (8 * seg.sample_width - 1))
        audio = samples / max_val
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio = trim_silence(audio, int(sr))
    sf.write(str(dest_wav), np.clip(audio, -1.0, 1.0), int(sr), subtype="PCM_16")
    return dest_wav


def input_devices() -> list[tuple[str, int | None]]:
    """Available microphone devices as [(label, device_index)]."""
    devices: list[tuple[str, int | None]] = [("Micro par défaut de Windows", None)]
    try:
        import sounddevice as sd
        mme = next((i for i, api in enumerate(sd.query_hostapis()) if api["name"] == "MME"), None)
        seen: set[str] = set()
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0 and (mme is None or dev["hostapi"] == mme):
                name = dev["name"]
                if name not in seen and "Mappeur" not in name and "Mapper" not in name:
                    seen.add(name)
                    devices.append((name, idx))
    except Exception as exc:
        log.warning("Liste des micros indisponible : %s", exc)
    return devices


def to_record_rate(audio: np.ndarray, rate: int) -> np.ndarray:
    """Convert a capture made at the rate of the device to RECORD_SR."""
    if rate == RECORD_SR or len(audio) == 0:
        return audio
    from math import gcd

    from scipy.signal import resample_poly
    common = gcd(int(rate), RECORD_SR)
    return resample_poly(audio, RECORD_SR // common, int(rate) // common).astype(np.float32)


class VoiceRecorderDialog(Dialog):
    """Record 15–30 s of the user's voice to clone with Pocket TTS (CPU) or Kyutai TTS."""

    PLAYS_VOICES = True
    HELP_TOPIC = "enregistrer"

    voice_saved = Signal(dict)

    def __init__(self, parent: QWidget | None, config: Config, language: str = "fr") -> None:
        super().__init__(
            parent,
            "Enregistrer une voix",
            "Enregistrez 15 à 30 secondes de voix claire, sans bruit de fond ni musique, depuis un micro ou "
            "depuis le son du PC (Discord, navigateur, podcast…), "
            "pour la cloner avec Pocket TTS (CPU) ou Qwen3-TTS Base.",
            width=620,
        )
        self.config = config
        self.language = language
        self._stream = None
        self._rate = RECORD_SR
        self._recording = False
        self._chunks: list[np.ndarray] = []
        self._audio: np.ndarray | None = None
        self._level = 0.0
        self._lock = threading.Lock()
        self._player = AudioPlayer()
        self._play_thread: threading.Thread | None = None
        self.saved_voice: dict | None = None

        # Microphone selection
        mic_row = QHBoxLayout()
        mic_row.addWidget(QLabel("Source :"))
        self.combo_mic = QComboBox()
        for label, idx in input_devices():
            self.combo_mic.addItem(f"Entrée : {label}", idx)
        for label, device_id in output_sources():
            self.combo_mic.addItem(f"Son du PC : {label}", device_id)
        self.combo_mic.setToolTip("« Son du PC » enregistre tout ce qui sort de cet appareil : choisissez celui "
                                  "où vous entendez la voix, et coupez les autres sons.")
        self.combo_mic.currentIndexChanged.connect(self._on_source_changed)
        mic_row.addWidget(self.combo_mic, 1)
        self.body.addLayout(mic_row)

        self.chk_consent = QCheckBox("J'ai l'accord de la personne dont j'enregistre la voix")
        self.chk_consent.setToolTip("Cloner la voix de quelqu'un sans son accord est interdit dans de nombreux pays.")
        self.chk_consent.hide()
        self.body.addWidget(self.chk_consent)

        # Sample script to read aloud
        self.script_lbl = script_lbl = QLabel(SAMPLE_SCRIPT)
        script_lbl.setWordWrap(True)
        script_lbl.setObjectName("Card")
        script_lbl.setContentsMargins(12, 10, 12, 10)
        self.body.addWidget(script_lbl)

        # Level meter + timer
        meter_row = QHBoxLayout()
        self.meter = QProgressBar()
        self.meter.setRange(0, 100)
        self.meter.setTextVisible(False)
        self.meter.setFixedHeight(12)
        self.lbl_time = QLabel("00:00  (15 à 30 s conseillées)")
        self.lbl_time.setObjectName("Muted")
        meter_row.addWidget(self.meter, 1)
        meter_row.addWidget(self.lbl_time)
        self.body.addLayout(meter_row)

        # Transport buttons
        ctrl = QHBoxLayout()
        self.btn_record = QPushButton("Enregistrer")
        self.btn_record.setObjectName("Primary")
        self.btn_record.clicked.connect(self._toggle_record)
        self.btn_play = QPushButton("Réécouter")
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self._play_preview)
        self.btn_clear = QPushButton("Recommencer")
        self.btn_clear.setEnabled(False)
        self.btn_clear.clicked.connect(self._clear_recording)
        ctrl.addWidget(self.btn_record)
        ctrl.addWidget(self.btn_play)
        ctrl.addWidget(self.btn_clear)
        self.body.addLayout(ctrl)

        # Voice metadata
        meta1 = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Nom de la voix (ex. Ma voix, Voix Léo)…")
        self.combo_gender = QComboBox()
        for g in GENDERS:
            self.combo_gender.addItem(g, g)
        meta1.addWidget(QLabel("Nom :"))
        meta1.addWidget(self.name_edit, 1)
        meta1.addWidget(QLabel("Genre :"))
        meta1.addWidget(self.combo_gender)
        self.body.addLayout(meta1)

        meta2 = QHBoxLayout()
        self.combo_engine = CloneEngineCombo()
        meta2.addWidget(QLabel("Moteur de lecture :"))
        meta2.addWidget(self.combo_engine, 1)
        self.body.addLayout(meta2)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(str(paths.RECORDED_VOICES_DIR))
        self.dir_edit.setToolTip("Dossier où enregistrer le fichier .wav de votre voix")
        btn_dir = QPushButton("Parcourir…")
        btn_dir.clicked.connect(self._pick_save_dir)
        dir_row.addWidget(QLabel("Dossier :"))
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(btn_dir)
        self.body.addLayout(dir_row)

        self.btn_save = QPushButton("Enregistrer cette voix")
        self.btn_save.setObjectName("Primary")
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self._save_voice)
        self.body.addWidget(self.btn_save)

        self.add_buttons(QDialogButtonBox.Close)

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)

    # ── Recording ────────────────────────────────────────────────────────────
    def _toggle_record(self) -> None:
        if self._recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _from_computer(self) -> bool:
        return isinstance(self.combo_mic.currentData(), str)

    def _on_source_changed(self, _index: int) -> None:
        self.chk_consent.setVisible(self._from_computer())
        self.script_lbl.setVisible(not self._from_computer())

    def _start_recording(self) -> None:
        self._player.stop()
        if self._from_computer() and not self.chk_consent.isChecked():
            QMessageBox.information(self, "Accord requis",
                                    "Cochez la case pour confirmer que la personne accepte que sa voix soit clonée.")
            return
        try:
            import sounddevice as sd
        except ImportError:
            QMessageBox.warning(self, "Micro indisponible", "Le module sounddevice n'est pas installé.")
            return
        with self._lock:
            self._chunks.clear()
            self._audio = None
            self._level = 0.0
        dev = self.combo_mic.currentData()

        def keep(mono: np.ndarray) -> None:
            rms = float(np.sqrt(np.mean(mono * mono)))
            with self._lock:
                self._chunks.append(mono)
                self._level = min(1.0, rms * 5.0)

        def callback(indata, _frames, _time, _status) -> None:
            keep(np.asarray(indata[:, 0], dtype=np.float32).copy())

        try:
            if self._from_computer():
                self._stream = LoopbackStream(dev, keep)
                self._stream.start()
                self._rate = self._stream.samplerate
            else:
                self._rate = RECORD_SR
                self._stream = sd.InputStream(samplerate=RECORD_SR, channels=1, dtype="float32",
                                              device=dev, callback=callback)
                self._stream.start()
        except Exception as exc:
            self._stream = None
            QMessageBox.warning(self, "Source inaccessible", f"Impossible d'enregistrer cette source :\n{exc}")
            return
        self.combo_mic.setEnabled(False)
        self._recording = True
        self.btn_record.setText("Arrêter l'enregistrement")
        self.btn_play.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.btn_save.setEnabled(False)
        self._timer.start()

    def _stop_recording(self) -> None:
        self._recording = False
        self._timer.stop()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        with self._lock:
            captured = np.concatenate(self._chunks)[:30 * self._rate] if self._chunks else None
            self._audio = to_record_rate(captured, self._rate) if captured is not None else None
            self._level = 0.0
        self.meter.setValue(0)
        self.combo_mic.setEnabled(True)
        self.btn_record.setText("Enregistrer")
        has_audio = self._audio is not None and len(self._audio) > RECORD_SR
        self.btn_play.setEnabled(has_audio)
        self.btn_clear.setEnabled(has_audio)
        self.btn_save.setEnabled(has_audio)
        if has_audio:
            secs = len(self._audio) / RECORD_SR
            self.lbl_time.setText(f"{int(secs // 60):02d}:{int(secs % 60):02d}  (prêt à réécouter ou enregistrer)")
            if float(np.max(np.abs(self._audio))) < 0.003:
                self.btn_save.setEnabled(False)
                self.lbl_time.setText("Aucun son capté : choisissez une autre source")
        else:
            self.lbl_time.setText("Trop court ou aucun son : recommencez")

    def _tick(self) -> None:
        with self._lock:
            n = sum(len(c) for c in self._chunks)
            lvl = self._level
        secs = n / self._rate
        if secs >= 30:
            self._stop_recording()
            return
        self.meter.setValue(int(lvl * 100))
        if n == 0 and self._from_computer():
            self.lbl_time.setText("En attente de son… lancez la lecture sur le PC")
            return
        self.lbl_time.setText(f"{int(secs // 60):02d}:{int(secs % 60):02d}  (15 à 30 s conseillées)")

    def _clear_recording(self) -> None:
        self._player.stop()
        with self._lock:
            self._chunks.clear()
            self._audio = None
        self.meter.setValue(0)
        self.lbl_time.setText("00:00  (15 à 30 s conseillées)")
        self.btn_play.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.btn_save.setEnabled(False)

    def _play_preview(self) -> None:
        if self._audio is None or len(self._audio) == 0:
            return
        self._player.stop()
        clip = self._audio.copy()
        self._play_thread = threading.Thread(
            target=lambda: self._player.play(clip, RECORD_SR), daemon=True
        )
        self._play_thread.start()

    def _pick_save_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choisir le dossier où enregistrer votre voix",
            self.dir_edit.text().strip() or str(paths.RECORDED_VOICES_DIR),
        )
        if folder:
            self.dir_edit.setText(folder)

    def _save_voice(self) -> None:
        if self._audio is None or len(self._audio) < RECORD_SR:
            QMessageBox.information(self, "Enregistrement trop court", "Enregistrez au moins quelques secondes de voix.")
            return
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.information(self, "Nom requis", "Donnez un nom à votre voix (ex. Ma voix).")
            self.name_edit.setFocus()
            return
        import soundfile as sf

        save_dir = Path(self.dir_edit.text().strip()) if self.dir_edit.text().strip() else paths.RECORDED_VOICES_DIR
        save_dir.mkdir(parents=True, exist_ok=True)
        safe = _safe_name(name)
        dest = save_dir / f"{safe}.wav"
        cleaned = trim_silence(self._audio, RECORD_SR)
        sf.write(str(dest), np.clip(cleaned, -1.0, 1.0), RECORD_SR, subtype="PCM_16")

        engine = self.combo_engine.currentData() or "pocket"
        gender = self.combo_gender.currentData() or ""
        prefix = "POCKET" if engine == "pocket" else "QWEN_CLONE"
        portable = paths.to_portable(dest)
        voice = {
            "id": f"{prefix}::{safe}",
            "name": f"{name} ({gender})" if gender else name,
            "engine": engine,
            "language": self.language,
            "gender": gender,
            "prompt": portable,
            "speaker_wav": portable,
            "is_custom": True,
        }
        voices = [v for v in self.config.custom_voices(engine) if v.get("id") != voice["id"]]
        voices.append(voice)
        self.config.data["custom_voices"][engine] = voices
        self.config.save()
        self.saved_voice = voice
        self.voice_saved.emit(voice)
        QMessageBox.information(
            self, "Voix enregistrée",
            f"Votre voix « {voice['name']} » est enregistrée dans :\n{dest}\n\n"
            "Elle est maintenant disponible dans la liste des voix et dans le Studio Vocal."
        )
        self.accept()

    def done(self, result: int) -> None:
        if self._recording:
            self._stop_recording()
        self._player.stop()
        super().done(result)
