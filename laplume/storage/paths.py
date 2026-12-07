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


def _is_writable(folder: Path) -> bool:
    """True when the application can create and write files inside *folder*."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _user_root() -> Path:
    """User data folder (AppData on Windows, Application Support on macOS, XDG on Linux)."""
    override = os.environ.get("LAPLUME_USER_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "LaPlumeLumineuse"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "LaPlumeLumineuse"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "LaPlumeLumineuse"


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
_CUSTOM_USER_DIR = bool(os.environ.get("LAPLUME_USER_DIR"))
_PROGRAM_WRITABLE = (not _CUSTOM_USER_DIR) and _is_writable(PROGRAM_DIR)

USER_VOICES_DIR = (PROGRAM_DIR / "voices") if _PROGRAM_WRITABLE else (USER_DIR / "voices")
RECORDED_VOICES_DIR = USER_VOICES_DIR / "recorded"
USER_PIPER_DIR = USER_VOICES_DIR / ("piper_downloaded" if _PROGRAM_WRITABLE else "piper")
DESIGNED_VOICES_DIR = USER_VOICES_DIR / "designs"     # voices described in the character sheet
HF_CACHE_DIR = USER_VOICES_DIR / "huggingface_cache"


def _local_root() -> Path:
    """Machine-specific cache/engines folder (LocalAppData, Library/Caches, XDG_CACHE_HOME)."""
    override = os.environ.get("LAPLUME_ENGINES_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "LaPlumeLumineuse"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "LaPlumeLumineuse"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "LaPlumeLumineuse"


def _engines_root() -> Path:
    """Keep speech engines inside the application directory when writable."""
    override = os.environ.get("LAPLUME_ENGINES_DIR")
    if override:
        return Path(override)
    if _PROGRAM_WRITABLE:
        return PROGRAM_DIR / "engines"
    return _local_root() / "engines"


ENGINES_DIR: Path = _engines_root()


def ensure_user_dirs() -> None:
    """Create every user folder that the application may write to."""
    for folder in (USER_DIR, LOGS_DIR, BACKUPS_DIR, RECORDED_VOICES_DIR, USER_PIPER_DIR,
                   DESIGNED_VOICES_DIR, HF_CACHE_DIR):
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
