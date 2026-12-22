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

VOICE_ENGINES = ("piper", "pocket", "kyutai", "edge", "qwen_clone")   # engines that can hold custom voices

THEME_NAMES = ("Améthyste", "Clair", "Nuit", "Parchemin", "Fantasy", "Bleu moderne",
               "Émeraude", "Rubis", "Soleil", "Personnalisé")
DEFAULT_THEME = "Améthyste"

DEFAULTS: dict[str, Any] = {
    "tts_engine": "piper",
    "selected_voice": "",
    "voice_male_id": "",
    "voice_female_id": "",
    "voice_fx": {"pitch_semitones": 0.0, "formant_ratio": 1.0, "speed": 1.0},
    "voice_profiles": [],
    "humanize": "off",
    "harmonize": True,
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
            return json.loads(path.read_text(encoding="utf-8-sig"))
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

    def set_voice_engine(self, voice_id: str, engine: str) -> None:
        """Read a cloned voice with another engine; its id, and so every character using it, stays."""
        for name in list(self.data.get("custom_voices", {})):
            voices = self.custom_voices(name)
            voice = next((v for v in voices if v.get("id") == voice_id), None)
            if voice:
                voices.remove(voice)
                self.custom_voices(engine).append({**voice, "engine": engine})
                self.save()
                return

    # ── Saved voice profiles (voice + pitch/formant/speed preset) ────────────
    def voice_profiles(self) -> list[dict]:
        """Return the list of user-created voice profiles."""
        profiles = self.data.setdefault("voice_profiles", [])
        return list(profiles) if isinstance(profiles, list) else []

    def save_voice_profile(self, profile: dict) -> dict:
        """Create or update a saved voice profile and persist it."""
        profiles = [p for p in self.voice_profiles() if p.get("id") != profile.get("id")]
        profiles.append(dict(profile))
        self.data["voice_profiles"] = profiles
        self.save()
        return profile

    def rename_voice_profile(self, profile_id: str, new_name: str) -> bool:
        """Rename an existing saved voice profile."""
        new_name = (new_name or "").strip()
        if not new_name:
            return False
        profiles = self.voice_profiles()
        for prof in profiles:
            if prof.get("id") == profile_id:
                prof["name"] = new_name
                self.data["voice_profiles"] = profiles
                self.save()
                return True
        return False

    def delete_voice_profile(self, profile_id: str) -> bool:
        """Delete a saved voice profile by id."""
        before = self.voice_profiles()
        after = [p for p in before if p.get("id") != profile_id]
        if len(after) == len(before):
            return False
        self.data["voice_profiles"] = after
        self.save()
        return True
