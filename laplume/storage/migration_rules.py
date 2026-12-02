"""Pure merge rules used by the v2 → v3 migration (no disk writes here,
except copying voice files the caller explicitly asks for)."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Callable, Iterable

from . import paths
from .config import VOICE_ENGINES

# Settings groups — see the merge rule shown to the user.
ENGINE_KEYS = (
    "tts_engine", "selected_voice", "voice_male_id", "voice_female_id",
    "ui_language", "emotion_mode", "cinematic_mode",
    "el_api_key", "el_voice_id", "el_voice_name", "el_stability", "el_style", "el_speed",
)
APPEARANCE_KEYS = ("theme", "custom_colors", "font_size", "dyslexia_mode")
DROPPED_KEYS = ("ambiance", "_live_ai_mode", "piper_voice_onnx")
DROPPED_BOOK_KEYS = ("voice_casting", "last_chapter", "detected_characters")

THEME_MAP = {
    "clair": "Clair", "nuit": "Nuit", "parchemin": "Parchemin", "fantasy": "Fantasy",
    "bleu moderne": "Bleu moderne", "personnalisé": "Personnalisé",
    "moderne": "Nuit", "noir/doré": "Nuit",
}

_NAME_RE = re.compile(r"^[A-ZÀ-Ý][a-zà-ÿ'\-]{1,19}(?: [A-ZÀ-Ý][a-zà-ÿ'\-]{1,19})?$")
_NOT_NAMES = {"Interlocuteur", "Narrateur", "Le", "La", "Les", "Il", "Elle"}

Resolver = Callable[[str], str]


# ── XTTS → Chatterbox ────────────────────────────────────────────────────────
def rename_voice_id(value: str) -> str:
    """Translate every legacy voice id to its v3 form."""
    if not isinstance(value, str) or not value:
        return value
    if value.startswith("XTTS::"):
        return "CHATTERBOX::" + value[len("XTTS::"):]
    if value.lower().endswith(".onnx"):
        return "PIPER::" + Path(value).stem
    return value


def rename_engines(obj: Any) -> Any:
    """Recursively rename the 'xtts' engine and XTTS:: ids to Chatterbox."""
    if isinstance(obj, dict):
        out = {}
        for key, val in obj.items():
            new_key = "chatterbox" if key == "xtts" else key
            if key == "engine" and val == "xtts":
                val = "chatterbox"
            elif key in ("id", "voice_id", "selected_voice", "voice_male_id", "voice_female_id"):
                val = rename_voice_id(val)
            out[new_key] = rename_engines(val)
        return out
    if isinstance(obj, list):
        return [rename_engines(v) for v in obj]
    if obj == "xtts":
        return "chatterbox"
    return obj


# ── Paths ────────────────────────────────────────────────────────────────────
def make_voice_resolver(legacy_dirs: Iterable[Path], log: list[str]) -> Resolver:
    """Build a function that turns a legacy absolute voice path into a portable one.

    Piper models are looked up by file name in the bundled voices; recorded
    WAV files are copied from the legacy folders into %APPDATA%.
    """
    legacy_dirs = [Path(d) for d in legacy_dirs]

    def find(name: str, subfolders: tuple[str, ...]) -> Path | None:
        for base in legacy_dirs:
            for sub in subfolders:
                candidate = base / sub / name
                if candidate.exists():
                    return candidate
        return None

    def resolve(value: str) -> str:
        if not value or value.startswith((paths.APP_TOKEN, paths.USER_TOKEN)):
            return value
        name = Path(value.replace("\\", "/")).name
        suffix = Path(name).suffix.lower()
        if suffix in (".onnx", ".json"):
            bundled = paths.BUNDLED_PIPER_DIR / name
            if bundled.exists():
                return paths.to_portable(bundled)
            source = Path(value) if Path(value).exists() else find(name, ("piper_models", "piper_models/custom"))
            target_dir = paths.USER_PIPER_DIR
        elif suffix in (".wav", ".mp3", ".flac", ".ogg"):
            source = find(name, ("recorded_voices",)) or (Path(value) if Path(value).exists() else None)
            target_dir = paths.RECORDED_VOICES_DIR
        else:
            return value
        if source is None:
            log.append(f"  ! fichier de voix introuvable : {name}")
            return value
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / name
        if not target.exists():
            shutil.copy2(source, target)
            log.append(f"  + voix copiée : {name}")
        return paths.to_portable(target)

    return resolve


def migrate_custom_voices(voices: dict, resolve: Resolver) -> dict:
    """Rewrite the paths stored in custom voices and normalise their ids."""
    out = {engine: [] for engine in VOICE_ENGINES}
    for engine, items in (voices or {}).items():
        engine = "chatterbox" if engine == "xtts" else engine
        if engine not in out:
            continue
        for voice in items or []:
            voice = dict(voice)
            for key in ("path", "config_path", "speaker_wav"):
                if voice.get(key):
                    voice[key] = resolve(voice[key])
            if engine == "piper" and voice.get("path"):
                voice["id"] = "PIPER::" + Path(voice["path"].replace("\\", "/")).stem
            voice["name"] = strip_emoji(voice.get("name", ""))
            out[engine].append(voice)
    return out


def strip_emoji(text: str) -> str:
    """Remove pictographic characters (the new interface uses no emoji)."""
    cleaned = re.sub(r"[\U0001F000-\U0001FFFF☀-➿️]", "", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def union_by_id(primary: list[dict], secondary: list[dict]) -> list[dict]:
    """Union of two voice lists; on duplicate ids *primary* wins."""
    seen = {v.get("id") for v in primary}
    return list(primary) + [v for v in secondary if v.get("id") not in seen]


# ── Settings ─────────────────────────────────────────────────────────────────
def merge_configs(recent: dict, setup: dict, resolve: Resolver) -> dict:
    """Apply the merge rule: engine → recent, appearance → SETUP."""
    recent = rename_engines(recent or {})
    setup = rename_engines(setup or {})
    merged: dict = {}
    for key in set(recent) | set(setup):
        if key in DROPPED_KEYS or key in ("custom_voices", "book_meta"):
            continue
        if key in APPEARANCE_KEYS:
            merged[key] = setup.get(key, recent.get(key))
        else:
            merged[key] = recent.get(key, setup.get(key))
    theme = str(merged.get("theme", "")).strip().lower()
    merged["theme"] = THEME_MAP.get(theme, "Nuit")
    cv_recent = migrate_custom_voices(recent.get("custom_voices", {}), resolve)
    cv_setup = migrate_custom_voices(setup.get("custom_voices", {}), resolve)
    merged["custom_voices"] = {e: union_by_id(cv_recent[e], cv_setup[e]) for e in VOICE_ENGINES}
    merged["book_meta"] = merge_book_meta(recent.get("book_meta", {}), setup.get("book_meta", {}))
    return merged


def merge_book_meta(recent: dict, setup: dict) -> dict:
    """Per-book union; SETUP (newer) wins on conflicts; stale keys dropped."""
    out: dict = {}
    for book in set(recent) | set(setup):
        meta = dict(recent.get(book, {}))
        meta.update(setup.get(book, {}))
        for key in DROPPED_BOOK_KEYS:
            meta.pop(key, None)
        out[book] = meta
    return out


# ── Reading positions ────────────────────────────────────────────────────────
def merge_memories(sources: list[tuple[dict, float]]) -> dict:
    """Merge several liseuse_memoire.json dicts.

    *sources* holds (data, file_mtime). Per book the most recent entry wins,
    ties are broken by the most advanced position.
    """
    library: list[str] = []
    positions: dict[str, dict] = {}
    current, current_time = None, -1.0
    for data, mtime in sorted(sources, key=lambda s: s[1], reverse=True):
        for book in data.get("__library__", []):
            if book not in library:
                library.append(book)
        if data.get("__current__") and mtime > current_time:
            current, current_time = data["__current__"], mtime
        for key, val in data.items():
            if key.startswith("__") or not isinstance(val, dict):
                continue
            entry = {"chunk": int(val.get("chunk", 0)), "total": int(val.get("total", 0)),
                     "updated": float(val.get("updated", mtime))}
            old = positions.get(key)
            if old is None or (entry["updated"], entry["chunk"]) > (old["updated"], old["chunk"]):
                positions[key] = entry
    merged: dict = {"__library__": library, "__current__": current}
    merged.update(positions)
    return merged


# ── Voice profiles (per-character choices) ───────────────────────────────────
def is_character_name(name: str) -> bool:
    """True for plausible character names (1–2 capitalised words)."""
    name = (name or "").strip()
    return bool(_NAME_RE.match(name)) and name not in _NOT_NAMES


def extract_character_choices(profiles: dict) -> dict[str, dict[str, str]]:
    """Keep only real user choices: a valid name with a voice that differs
    from the book's narrator voice. Returns {book: {character: voice_id}}."""
    profiles = rename_engines(profiles or {})
    result: dict[str, dict[str, str]] = {}
    for book, data in profiles.get("books", {}).items():
        narrator_voice = (data.get("narrator") or {}).get("voice_id", "")
        choices = {
            name: info.get("voice_id", "")
            for name, info in (data.get("characters") or {}).items()
            if is_character_name(name) and info.get("voice_id") and info["voice_id"] != narrator_voice
        }
        if choices:
            result[book] = choices
    return result
