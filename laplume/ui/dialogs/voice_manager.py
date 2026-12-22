"""« Gérer les voix » : my voices, adding Piper voices, sharing."""
from __future__ import annotations

from laplume.tts.natural import preferred_clone_index

import re
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialogButtonBox, QFileDialog, QGridLayout, QInputDialog,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QWidget)

from laplume.storage import paths
from laplume.storage.config import VOICE_ENGINES, Config
from laplume.tts.voice_pack import EXTENSION, VoicePackError, export_voice, import_voice

from .base import Dialog
from .piper_download import PiperDownloadDialog
from .voice_recorder import VoiceRecorderDialog, convert_to_reference_wav

ENGINE_NAMES = {
    "piper": "Piper",
    "edge": "Microsoft Edge",
    "pocket": "Pocket TTS (clonage)",
    "kyutai": "Kyutai TTS",
    "qwen_clone": "Qwen3-TTS Base (clonage)",
}
GENDERS = ["homme", "femme", "enfant", "neutre"]


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\- ]", "", name).strip() or "voix"


class VoiceManagerDialog(Dialog):
    """Lists custom voices and offers every way to add one."""

    voices_changed = Signal()

    def __init__(self, parent: QWidget | None, config: Config) -> None:
        super().__init__(parent, "Gérer les voix",
                         "Vos voix personnelles et les voix gratuites à télécharger.", width=640)
        self.config = config
        self.list = QListWidget()
        self.list.setMinimumHeight(150)
        self.body.addWidget(self.list)
        manage = QGridLayout()
        btn_share = QPushButton("Partager la voix sélectionnée…")
        btn_share.setToolTip(f"Crée un fichier {EXTENSION} que d'autres peuvent importer dans leur logiciel")
        btn_share.clicked.connect(self._share)
        btn_import = QPushButton("Importer une voix…")
        btn_import.setToolTip(f"Ajoute une voix reçue (fichier {EXTENSION})")
        btn_import.clicked.connect(self._import)
        btn_delete = QPushButton("Supprimer la voix sélectionnée")
        btn_delete.setObjectName("Danger")
        btn_delete.clicked.connect(self._delete)
        manage.addWidget(btn_share, 0, 0)
        manage.addWidget(btn_import, 0, 1)
        manage.addWidget(btn_delete, 1, 0, 1, 2)
        self.body.addLayout(manage)

        grid = QGridLayout()
        actions = (("Enregistrer ma voix au micro…", self._record_voice),
                   ("Importer un fichier audio (.wav / .mp3)…", self._add_local_clone),
                   ("Télécharger des voix Piper…", self._download_piper),
                   ("Ajouter une voix Piper (.onnx)…", self._add_piper),
                   ("Ajouter une voix Edge…", self._add_edge))
        for index, (label, slot) in enumerate(actions):
            button = QPushButton(label)
            button.clicked.connect(slot)
            grid.addWidget(button, index // 2, index % 2)
        self.body.addLayout(grid)
        self.add_buttons(QDialogButtonBox.Close)
        self._refresh()

    # ── List ─────────────────────────────────────────────────────────────────
    def _refresh(self) -> None:
        self.list.clear()
        for engine in VOICE_ENGINES:
            for voice in self.config.custom_voices(engine):
                item = QListWidgetItem(f"{voice.get('name', '?')}  ·  {ENGINE_NAMES.get(engine, engine)}"
                                       + (f"  ·  {voice['gender']}" if voice.get("gender") else ""))
                item.setData(Qt.UserRole, (engine, voice.get("id")))
                self.list.addItem(item)
        if not self.list.count():
            self.list.addItem("Aucune voix personnelle pour l'instant.")

    def _store(self, engine: str, voice: dict) -> None:
        voices = [v for v in self.config.custom_voices(engine) if v.get("id") != voice["id"]]
        voices.append({**voice, "engine": engine, "is_custom": True})
        self.config.data["custom_voices"][engine] = voices
        self.config.save()
        self._refresh()
        self.voices_changed.emit()

    def _delete(self) -> None:
        item = self.list.currentItem()
        data = item.data(Qt.UserRole) if item else None
        if not data:
            return
        engine, voice_id = data
        if QMessageBox.question(self, "Supprimer la voix", f"Supprimer « {item.text().split('  ·')[0]} » ?") \
                != QMessageBox.Yes:
            return
        self.config.data["custom_voices"][engine] = [
            v for v in self.config.custom_voices(engine) if v.get("id") != voice_id]
        for key in ("selected_voice", "voice_male_id", "voice_female_id"):
            if self.config.data.get(key) == voice_id:
                self.config.data[key] = ""
        self.config.save()
        self._refresh()
        self.voices_changed.emit()

    # ── Sharing ──────────────────────────────────────────────────────────────
    def _selected_voice(self) -> dict | None:
        item = self.list.currentItem()
        data = item.data(Qt.UserRole) if item else None
        if not data:
            return None
        engine, voice_id = data
        return next((v for v in self.config.custom_voices(engine) if v.get("id") == voice_id), None)

    def _share(self) -> None:
        voice = self._selected_voice()
        if not voice:
            QMessageBox.information(self, "Partager une voix", "Sélectionnez d'abord une de vos voix dans la liste.")
            return
        target, _ = QFileDialog.getSaveFileName(self, "Partager la voix", f"{_safe_name(voice.get('name', 'voix'))}{EXTENSION}",
                                                f"Voix La Plume Lumineuse (*{EXTENSION})")
        if not target:
            return
        author = self._ask("Partager la voix", "Votre nom (facultatif, affiché à ceux qui l'importent) :")
        try:
            path = export_voice(voice, Path(target), author)
        except (VoicePackError, OSError) as exc:
            QMessageBox.warning(self, "Partage impossible", str(exc))
            return
        QMessageBox.information(self, "Voix partagée",
                                f"Fichier créé :\n{path}\n\nEnvoyez-le à la personne de votre choix.")

    def _import(self) -> None:
        source, _ = QFileDialog.getOpenFileName(self, "Importer une voix", "", f"Voix La Plume Lumineuse (*{EXTENSION})")
        if not source:
            return
        try:
            voice = import_voice(Path(source))
        except (VoicePackError, OSError) as exc:
            QMessageBox.warning(self, "Import impossible", str(exc))
            return
        self._store(voice["engine"], voice)
        by = f" (de {voice['author']})" if voice.get("author") else ""
        QMessageBox.information(self, "Voix importée", f"« {voice['name']} »{by} est ajoutée à vos voix.")

    # ── Adding voices ────────────────────────────────────────────────────────
    def _ask(self, title: str, label: str, default: str = "") -> str:
        text, ok = QInputDialog.getText(self, title, label, text=default)
        return text.strip() if ok else ""

    def _ask_gender(self, title: str) -> str:
        gender, ok = QInputDialog.getItem(self, title, "Genre de la voix :", GENDERS, 0, False)
        return gender if ok else ""

    def _download_piper(self) -> None:
        dialog = PiperDownloadDialog(self)
        dialog.voices_changed.connect(self.voices_changed.emit)
        dialog.exec()

    def _add_piper(self) -> None:
        onnx, _ = QFileDialog.getOpenFileName(self, "Modèle Piper", "", "Modèle Piper (*.onnx)")
        if not onnx:
            return
        cfg = onnx + ".json"
        if not Path(cfg).exists():
            cfg, _ = QFileDialog.getOpenFileName(self, "Configuration du modèle", str(Path(onnx).parent),
                                                 "Configuration Piper (*.json)")
            if not cfg:
                return
        name = self._ask("Ajouter une voix Piper", "Nom affiché :", Path(onnx).stem)
        if not name:
            return
        paths.USER_PIPER_DIR.mkdir(parents=True, exist_ok=True)
        dest = paths.USER_PIPER_DIR / Path(onnx).name
        shutil.copy2(onnx, dest)
        shutil.copy2(cfg, dest.with_suffix(".onnx.json"))
        self._store("piper", {"id": f"PIPER::{dest.stem}", "name": name, "language": "fr",
                              "gender": self._ask_gender("Ajouter une voix Piper"),
                              "path": paths.to_portable(dest),
                              "config_path": paths.to_portable(dest.with_suffix(".onnx.json"))})

    def _record_voice(self) -> None:
        dialog = VoiceRecorderDialog(self, self.config)
        dialog.voice_saved.connect(lambda _v: (self._refresh(), self.voices_changed.emit()))
        dialog.exec()

    def _add_local_clone(self) -> None:
        audio_path, _ = QFileDialog.getOpenFileName(
            self, "Importer un fichier audio (.wav ou .mp3)", "",
            "Fichiers audio (*.wav *.mp3 *.flac *.ogg);;Tous les fichiers (*.*)",
        )
        if not audio_path:
            return
        engine_label, ok = QInputDialog.getItem(
            self, "Moteur de clonage local", "Moteur hors ligne :",
            ["Pocket TTS (processeur)", "Qwen3-TTS Base (NVIDIA)"], preferred_clone_index(), False,
        )
        if not ok:
            return
        engine = "pocket" if engine_label.startswith("Pocket") else "qwen_clone"
        name = self._ask("Importer un extrait vocal", "Nom de la voix (ex. Ma voix, Enfant…) :", Path(audio_path).stem)
        if not name:
            return
        gender = self._ask_gender("Importer un extrait vocal")
        paths.RECORDED_VOICES_DIR.mkdir(parents=True, exist_ok=True)
        dest = paths.RECORDED_VOICES_DIR / f"{_safe_name(name)}.wav"
        try:
            convert_to_reference_wav(Path(audio_path), dest)
        except Exception as exc:
            QMessageBox.warning(self, "Import audio impossible", f"Impossible de convertir ce fichier audio :\n{exc}")
            return
        portable = paths.to_portable(dest)
        prefix = "POCKET" if engine == "pocket" else "QWEN_CLONE"
        self._store(engine, {
            "id": f"{prefix}::{_safe_name(name)}",
            "name": f"{name} ({gender})" if gender else name,
            "language": "fr",
            "gender": gender,
            "prompt": portable,
            "speaker_wav": portable,
        })

    def _add_edge(self) -> None:
        voice_id = self._ask("Ajouter une voix Edge", "Identifiant Edge (ex. fr-CA-SylvieNeural) :")
        if not voice_id:
            return
        name = self._ask("Ajouter une voix Edge", "Nom affiché :", voice_id) or voice_id
        self._store("edge", {"id": f"EDGE::{voice_id}", "name": name, "voice_id": voice_id,
                             "language": voice_id[:2] if voice_id[:2] != "fr" else "fr",
                             "gender": self._ask_gender("Ajouter une voix Edge")})
