"""Application settings (laplume_config.json), kept compatible with v2.

The file stays a plain JSON dict so that older keys survive untouched; this
module adds defaults, atomic writes and typed helpers on top.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)

VOICE_ENGINES = ("piper",)   # engines that can hold custom voices

THEME_NAMES = ("Améthyste", "Clair", "Nuit", "Parchemin", "Fantasy", "Bleu moderne",
               "Émeraude", "Rubis", "Soleil", "Personnalisé")
DEFAULT_THEME = "Améthyste"

DEFAULTS: dict[str, Any] = {
    "tts_engine": "piper",
    "selected_voice": "",
    "voice_male_id": "",
    "voice_female_id": "",
    "ui_language": "fr",
    "theme": DEFAULT_THEME,
    "custom_colors": {},
    "font_size": 18,
    "dyslexia_mode": False,
    "emotion_mode": True,
    "cinematic_mode": False,
    "speed": 100,
    "volume": 95,
    "el_api_key": "",
    "el_voice_id": "",
    "el_voice_name": "",
    "el_stability": 55,
    "el_style": 40,
    "el_speed": 90,
    "book_meta": {},
    "custom_voices": {engine: [] for engine in VOICE_ENGINES},
    "library_width": 280,
    "settings_visible": False,
    "models_dir": "",
    "engines_dir": "",
}


def read_json(path: Path, default: Any) -> Any:
    """Read a JSON file, returning *default* when missing or unreadable."""
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Lecture impossible de %s : %s", path, exc)
    return default


def write_json_atomic(path: Path, data: Any) -> None:
    """Write JSON through a temporary file so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def with_defaults(data: dict) -> dict:
    """Return a copy of *data* where every missing key gets its default."""
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(data or {})
    voices = merged.get("custom_voices") or {}
    merged["custom_voices"] = {e: list(voices.get(e, [])) for e in VOICE_ENGINES}
    if merged.get("tts_engine") == "edge":
        merged["tts_engine"] = "piper"
    for key in ("selected_voice", "voice_male_id", "voice_female_id"):
        if str(merged.get(key, "")).startswith("EDGE::"):
            merged[key] = ""
    if merged.get("theme") not in THEME_NAMES:
        merged["theme"] = DEFAULT_THEME
    return merged


class Config:
    """Thin wrapper around the settings dict with load/save helpers."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or paths.CONFIG_FILE
        self.data: dict = with_defaults(read_json(self.path, {}))

    def get(self, key: str, default: Any = None) -> Any:
        """Return a setting, falling back to the built-in default."""
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> None:
        """Change a setting and persist it immediately by default."""
        self.data[key] = value
        if save:
            self.save()

    def save(self) -> None:
        """Persist the settings to disk."""
        try:
            write_json_atomic(self.path, self.data)
        except OSError as exc:
            log.error("Sauvegarde des réglages impossible : %s", exc)

    # ── Book metadata (title, notes, favourites, per-character voices) ──────
    def book_meta(self, book_path: str) -> dict:
        """Return (and create if needed) the metadata dict of one book."""
        return self.data.setdefault("book_meta", {}).setdefault(book_path, {})

    def custom_voices(self, engine: str) -> list[dict]:
        """Return the user's custom voices for one engine."""
        return self.data.setdefault("custom_voices", {}).setdefault(engine, [])
