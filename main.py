"""Entry point of La Plume Lumineuse 3.

Start-up safety net, in order:
1. silence noisy third-party warnings (torch, transformers…);
2. create the user folders and configure logging in %APPDATA%;
3. install a global crash hook that writes logs/crash_log.txt and shows a
   readable message instead of a silent exit;
4. make sure PySide6 is available (auto-install only when running from source);
5. migrate v2 data once, then open the main window.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
import subprocess
import sys
import traceback
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from laplume import APP_NAME, APP_VERSION  # noqa: E402
from laplume.storage import paths  # noqa: E402

log = logging.getLogger("laplume")


def silence_warnings() -> None:
    """Hide technical warnings from heavy ML libraries."""
    warnings.filterwarnings("ignore")
    for key, value in {
        "PYTHONWARNINGS": "ignore",
        "TRANSFORMERS_VERBOSITY": "error",
        "DIFFUSERS_VERBOSITY": "error",
        "TF_CPP_MIN_LOG_LEVEL": "3",
        "TQDM_DISABLE": "1",
        "HF_HUB_DISABLE_PROGRESS_BARS": "1",
        "HF_HUB_VERBOSITY": "error",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }.items():
        os.environ.setdefault(key, value)


def setup_logging() -> None:
    """Rotating log file in %APPDATA%\\LaPlumeLumineuse\\logs."""
    paths.ensure_user_dirs()
    handler = logging.handlers.RotatingFileHandler(
        paths.APP_LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s : %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    log.info("Démarrage de %s %s", APP_NAME, APP_VERSION)


def install_crash_hook() -> None:
    """Write any uncaught exception to crash_log.txt and tell the user."""

    def hook(exc_type, exc_value, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            paths.CRASH_LOG_FILE.write_text(text, encoding="utf-8")
        except OSError:
            pass
        log.critical("Erreur non gérée :\n%s", text)
        print(text, file=sys.__stderr__)
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance():
                QMessageBox.critical(
                    None, "Erreur inattendue",
                    "Une erreur inattendue s'est produite.\n\n"
                    f"{exc_value}\n\nLe détail est enregistré dans :\n{paths.CRASH_LOG_FILE}")
        except Exception:
            pass

    sys.excepthook = hook


def preload_onnxruntime() -> None:
    """Load Piper's onnxruntime before Qt: Qt prepends its own DLLs to PATH,
    which can break onnxruntime's native loading afterwards (seen in v2)."""
    try:
        import onnxruntime  # noqa: F401
    except Exception as exc:
        log.warning("onnxruntime indisponible (voix Piper) : %s", exc)


def ensure_pyside6() -> bool:
    """Return True when PySide6 can be imported (installs it from source runs)."""
    try:
        import PySide6  # noqa: F401
        return True
    except ImportError:
        pass
    if getattr(sys, "frozen", False):
        return False
    log.warning("PySide6 absent : installation automatique")
    subprocess.run([sys.executable, "-m", "pip", "install", "PySide6", "--quiet"], check=False)
    try:
        import PySide6  # noqa: F401
        return True
    except ImportError:
        return False


def main() -> int:
    """Launch the application and return its exit code."""
    silence_warnings()
    setup_logging()
    install_crash_hook()
    preload_onnxruntime()
    if not ensure_pyside6():
        print("PySide6 est introuvable. Installez-le avec : pip install PySide6", file=sys.stderr)
        return 1

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    if paths.APP_ICON_FILE.exists():
        app.setWindowIcon(QIcon(str(paths.APP_ICON_FILE)))

    from PySide6.QtCore import QEventLoop, QTimer
    from laplume.ui.splash import SplashScreen
    splash = SplashScreen()
    splash.show()
    splash.set_progress(20, "Chargement de l'interface…")

    # Fresh start: v2 data is no longer imported automatically (user's choice
    # after the hard-drive change). Manual import, if ever needed:
    #   python -m laplume.storage.migration

    from laplume.ui.main_window import MainWindow
    splash.set_progress(40, "Ouverture de la bibliothèque…")
    window = MainWindow()

    # Wait for the last book to load, then warm up the voice and pre-generate
    # the first 3 segments while the splash screen is displayed so Play is instant.
    if any(t.isRunning() for t in getattr(window.library, "_loaders", ())):
        loop = QEventLoop()
        window.library.book_loaded.connect(loop.quit)
        window.library.load_failed.connect(loop.quit)
        QTimer.singleShot(10_000, loop.quit)
        loop.exec()

    preloader = window.reading._preloader
    if preloader and preloader.isRunning():
        target = 3
        splash.set_progress(55, "Initialisation de la voix et des premiers passages…")
        loop = QEventLoop()

        def on_prog(done: int, total: int) -> None:
            goal = min(target, max(1, total))
            pct = 55 + int(min(done, goal) / goal * 40)
            splash.set_progress(pct, f"Préparation audio ({min(done, goal)}/{goal})…")
            if done >= goal:
                loop.quit()

        preloader.progress.connect(on_prog)
        preloader.finished.connect(loop.quit)
        QTimer.singleShot(45_000, loop.quit)
        loop.exec()

    splash.finish(window)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
