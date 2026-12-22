"""One-time installation of a speech engine (natural voices, cloned voice),
with progress and a Cancel button. Commands run in a separate process (QProcess)."""
from __future__ import annotations

import re
import shutil

from PySide6.QtCore import QProcess, QProcessEnvironment
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPlainTextEdit, QProgressBar, QWidget

from laplume.storage import paths
from laplume.tts.base import Engine

from .base import Dialog

STEP_RE = re.compile(r"^(Collecting|Downloading|Installing collected packages|Successfully installed)\s*(.*)")


class EngineInstallDialog(Dialog):
    """Run the engine's install commands; the user can cancel at any time."""

    def __init__(self, parent: QWidget | None, engine: Engine) -> None:
        size = getattr(engine, "install_size", "") or "plusieurs Go"
        super().__init__(parent, f"Installer {engine.label}",
                         f"Ce moteur s'installe une seule fois ({size}). Comptez 5 à 20 minutes selon "
                         "votre connexion. Vous pouvez annuler à tout moment.", width=620)
        self.engine = engine
        self.progress = QProgressBar()
        self.progress.setObjectName("Loading")
        self.progress.setRange(0, 0)
        self.body.addWidget(self.progress)
        self.step = QLabel("Préparation…")
        self.body.addWidget(self.step)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(400)
        self.log.setMinimumHeight(140)
        self.body.addWidget(self.log)
        self.box = self.add_buttons(QDialogButtonBox.Cancel)
        self._packages = 0
        self.success = False
        self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        paths.HF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self._pip_tmp = paths.ENGINES_DIR / ".tmp"
        self._pip_tmp.mkdir(parents=True, exist_ok=True)
        env.insert("HF_HOME", str(paths.HF_CACHE_DIR))
        env.insert("HF_HUB_CACHE", str(paths.HF_CACHE_DIR))
        env.insert("TEMP", str(self._pip_tmp))
        env.insert("TMP", str(self._pip_tmp))
        self.process.setProcessEnvironment(env)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        if hasattr(engine, "client"):
            engine.client.close()
        space_err = engine.disk_space_error() if hasattr(engine, "disk_space_error") else ""
        if space_err:
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.step.setText("Espace disque insuffisant.")
            self.log.appendPlainText(space_err)
            self.box.button(QDialogButtonBox.Cancel).setText("Fermer")
            return
        self._commands = engine.install_commands()
        self._run_next()

    def _run_next(self) -> None:
        command = self._commands.pop(0)
        self.process.start(command[0], command[1:])

    def _read(self) -> None:
        text = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            self.log.appendPlainText(line)
            match = STEP_RE.match(line)
            if not match:
                if line.startswith(("Téléchargement du modèle", "Modèles prêts")):
                    self.step.setText(line)
                continue
            verb = match.group(1)
            if verb == "Collecting":
                self._packages += 1
                self.step.setText(f"Recherche des composants… ({self._packages})")
            elif verb == "Downloading":
                self.step.setText(f"Téléchargement : {match.group(2)[:70]}")
            elif verb.startswith("Installing"):
                self.step.setText("Installation des composants…")

    def _finished(self, code: int, _status) -> None:
        if code == 0 and self._commands:
            self._run_next()
            return
        shutil.rmtree(self._pip_tmp, ignore_errors=True)
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if code == 0 else 0)
        if code == 0:
            self.engine.mark_installed()
        self.success = code == 0 and self.engine.available()
        self.step.setText(f"{self.engine.label} est installé. Vous pouvez l'utiliser." if self.success
                          else "L'installation a échoué ou a été annulée. Détails ci-dessus.")
        cancel = self.box.button(QDialogButtonBox.Cancel)
        cancel.setText("Fermer")

    def reject(self) -> None:
        if self.process.state() != QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(3000)
        shutil.rmtree(self._pip_tmp, ignore_errors=True)
        super().reject()
