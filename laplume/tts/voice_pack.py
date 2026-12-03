"""Voice packs (.plumevoix): share a personal voice with other users.

A pack is a zip file holding ``voice.json`` (name, engine, gender, language)
and the voice's files (recorded WAV for a cloned voice, .onnx + .onnx.json
for a Piper voice). Edge and ElevenLabs voices only need the JSON.
"""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from laplume.storage import paths

EXTENSION = ".plumevoix"
FORMAT_VERSION = 1
FILE_KEYS = ("speaker_wav", "path", "config_path")
SHARED_FIELDS = ("name", "engine", "language", "gender", "style", "voice_id", "author")


class VoicePackError(RuntimeError):
    """Readable error for an invalid or unreadable pack."""


def _safe(name: str) -> str:
    return re.sub(r"[^\w\- ]", "", name).strip() or "voix"


def export_voice(voice: dict, target: Path, author: str = "") -> Path:
    """Write *voice* and its files into a .plumevoix pack."""
    target = target.with_suffix(EXTENSION)
    meta = {k: voice[k] for k in SHARED_FIELDS if voice.get(k)}
    meta.update({"format": FORMAT_VERSION, "author": author or voice.get("author", ""), "files": {}})
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as pack:
        for key in FILE_KEYS:
            source = Path(paths.from_portable(voice.get(key, ""))) if voice.get(key) else None
            if source is None:
                continue
            if not source.exists():
                raise VoicePackError(f"Fichier de la voix introuvable : {source.name}")
            pack.write(source, f"files/{source.name}")
            meta["files"][key] = source.name
        pack.writestr("voice.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return target


def import_voice(source: Path) -> dict:
    """Unpack a .plumevoix into %APPDATA% and return the voice to store in the config."""
    try:
        with zipfile.ZipFile(source) as pack:
            meta = json.loads(pack.read("voice.json").decode("utf-8"))
            engine = meta.get("engine", "")
            if engine not in ("chatterbox", "clone", "piper", "edge", "elevenlabs"):
                raise VoicePackError("Type de voix inconnu dans ce fichier.")
            folder = paths.RECORDED_VOICES_DIR if engine in ("chatterbox", "clone") else paths.USER_PIPER_DIR
            folder.mkdir(parents=True, exist_ok=True)
            voice = {k: meta[k] for k in SHARED_FIELDS if meta.get(k)}
            for key, file_name in (meta.get("files") or {}).items():
                name = Path(file_name).name                 # never trust paths inside the zip
                dest = folder / name
                if dest.exists() and key == "speaker_wav":
                    dest = folder / f"{_safe(meta.get('name', 'voix'))}_{name}"
                dest.write_bytes(pack.read(f"files/{file_name}"))
                voice[key] = paths.to_portable(dest)
    except (zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise VoicePackError(f"Ce fichier n'est pas une voix La Plume Lumineuse valide ({exc}).") from exc
    prefix = {"chatterbox": "CHATTERBOX", "clone": "CLONE", "piper": "PIPER", "edge": "EDGE",
              "elevenlabs": "EL"}[voice["engine"]]
    if voice["engine"] == "piper" and voice.get("path"):
        ident = Path(voice["path"].replace("\\", "/")).stem
    else:
        ident = voice.get("voice_id") or _safe(voice.get("name", "voix"))
    voice["id"] = f"{prefix}::{ident}"
    voice["name"] = voice.get("name") or ident
    return voice
