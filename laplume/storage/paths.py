"""Single source of truth for every path used by the application.

Two roots exist:
- the *program* root (read-only resources: assets, bundled Piper voices);
- the *user* root in %APPDATA%\\LaPlumeLumineuse (config, library, logs,
  recorded voices). Nothing is ever written next to the executable.

Internal paths are stored in JSON in portable form (``{APP}/...`` or
``{USER}/...``) so that moving or reinstalling the program never breaks them.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_TOKEN = "{APP}"
USER_TOKEN = "{USER}"


def _program_root() -> Path:
    """Folder holding assets/ and voices/ (PyInstaller-aware)."""
    if getattr(sys, "frozen", False):
        bundle = getattr(sys, "_MEIPASS", None)
        return Path(bundle) if bundle else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _user_root() -> Path:
    """%APPDATA%\\LaPlumeLumineuse, overridable with LAPLUME_USER_DIR (tests)."""
    override = os.environ.get("LAPLUME_USER_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "LaPlumeLumineuse"


# ── Program (read-only) ──────────────────────────────────────────────────────
PROGRAM_DIR: Path = _program_root()
ASSETS_DIR = PROGRAM_DIR / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
FONTS_DIR = ASSETS_DIR / "fonts"
THEMES_DIR = ASSETS_DIR / "themes"
HELP_DIR = ASSETS_DIR / "help"
CHARACTER_RULE_FILE = HELP_DIR / "regle_personnages.md"
LOGO_FILE = ASSETS_DIR / "logo.png"
APP_ICON_FILE = ASSETS_DIR / "icon.ico"
BUNDLED_PIPER_DIR = PROGRAM_DIR / "voices" / "piper_models"

# ── User data ────────────────────────────────────────────────────────────────
USER_DIR: Path = _user_root()
CONFIG_FILE = USER_DIR / "laplume_config.json"
MEMORY_FILE = USER_DIR / "liseuse_memoire.json"
VOICE_PROFILE_FILE = USER_DIR / "voice_profiles.json"
LOGS_DIR = USER_DIR / "logs"
APP_LOG_FILE = LOGS_DIR / "laplume.log"
CRASH_LOG_FILE = LOGS_DIR / "crash_log.txt"
TTS_DEBUG_LOG_FILE = LOGS_DIR / "tts_runtime_debug.jsonl"
MIGRATION_LOG_FILE = LOGS_DIR / "migration.log"
MIGRATION_MARKER = USER_DIR / "migration_done.json"
BACKUPS_DIR = USER_DIR / "backups"
USER_VOICES_DIR = USER_DIR / "voices"
RECORDED_VOICES_DIR = USER_VOICES_DIR / "recorded"
USER_PIPER_DIR = USER_VOICES_DIR / "piper"
DESIGNED_VOICES_DIR = USER_VOICES_DIR / "designs"     # voices described in the character sheet


def _local_root() -> Path:
    """%LOCALAPPDATA%/LaPlumeLumineuse: large, machine-specific files (speech engines)."""
    override = os.environ.get("LAPLUME_ENGINES_DIR")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "LaPlumeLumineuse"


ENGINES_DIR: Path = _local_root() / "engines"


def ensure_user_dirs() -> None:
    """Create every user folder that the application may write to."""
    for folder in (USER_DIR, LOGS_DIR, BACKUPS_DIR, RECORDED_VOICES_DIR, USER_PIPER_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def to_portable(path: str | Path) -> str:
    """Return ``{APP}/...`` or ``{USER}/...`` when *path* lives under a root."""
    if not path:
        return ""
    p = Path(path)
    for root, token in ((USER_DIR, USER_TOKEN), (PROGRAM_DIR, APP_TOKEN)):
        try:
            rel = p.resolve().relative_to(root.resolve())
        except (ValueError, OSError):
            continue
        return f"{token}/{rel.as_posix()}"
    return str(p)


def from_portable(value: str) -> str:
    """Inverse of :func:`to_portable`; plain paths are returned unchanged."""
    if not value:
        return ""
    for token, root in ((APP_TOKEN, PROGRAM_DIR), (USER_TOKEN, USER_DIR)):
        if value.startswith(token):
            rel = value[len(token):].lstrip("/\\")
            return str(root / Path(rel))
    return value


def drive_is_present(path: str | Path) -> bool:
    """True when the drive (or UNC share) holding *path* is reachable.

    Used to tell a deleted book from a book on an unplugged USB drive.
    """
    anchor = Path(path).anchor
    if not anchor:
        return True
    try:
        return Path(anchor).exists()
    except OSError:
        return False
