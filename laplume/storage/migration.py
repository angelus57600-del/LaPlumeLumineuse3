"""One-time migration of La Plume Lumineuse 2 data into %APPDATA%.

Legacy folders are only *read*: their files are copied as ``.bak`` into
``backups/migration_<date>/`` and never modified. The result is written to
the v3 user folder and a summary goes to ``logs/migration.log``.
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import datetime
from pathlib import Path

from . import paths
from .config import read_json, with_defaults, write_json_atomic
from .library import TEST_ENTRIES, book_status
from .migration_rules import (
    extract_character_choices,
    make_voice_resolver,
    merge_configs,
    merge_memories,
)

log = logging.getLogger(__name__)

LEGACY_FILES = ("laplume_config.json", "liseuse_memoire.json", "voice_profiles.json")


def default_legacy_sources() -> dict[str, list[Path]]:
    """Candidate folders of the two v2 versions, most likely first."""
    root = paths.PROGRAM_DIR.parent
    fixed = Path(r"C:\Logiciels IA")
    desktop = Path.home() / "Desktop" / "aide claude"
    return {
        "recente": [root / "Angelus licence" / "work_liseuse",
                    fixed / "Angelus licence" / "work_liseuse"],
        "setup": [root / "liseuse" / "LA PLUME_LUMINEUSE_SETUP",
                  fixed / "liseuse" / "LA PLUME_LUMINEUSE_SETUP",
                  desktop / "liseuse" / "LA PLUME_LUMINEUSE_SETUP"],
    }


def find_sources(candidates: dict[str, list[Path]]) -> dict[str, Path]:
    """Keep, for each label, the first folder that contains a v2 config."""
    found: dict[str, Path] = {}
    for label, folders in candidates.items():
        for folder in folders:
            if (Path(folder) / "laplume_config.json").exists():
                found[label] = Path(folder)
                break
    return found


def needs_migration() -> bool:
    """True when v3 has never run and no migration was done yet."""
    return not paths.MIGRATION_MARKER.exists() and not paths.CONFIG_FILE.exists()


def _backup(sources: dict[str, Path], summary: list[str]) -> Path:
    """Copy every legacy data file to backups/ as .bak (never overwrite)."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_root = paths.BACKUPS_DIR / f"migration_{stamp}"
    for label, folder in sources.items():
        for name in LEGACY_FILES:
            src = folder / name
            if not src.exists():
                continue
            dest = target_root / label / f"{name}.bak"
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(src, dest)
                summary.append(f"  sauvegarde : {label}/{name}.bak")
    return target_root


def _clean_library(memory: dict, summary: list[str]) -> dict:
    """Remove test entries and deleted files; keep unplugged-drive books."""
    library = memory.get("__library__", [])
    kept, removed, unavailable = [], [], []
    for book in library:
        status = "missing" if book in TEST_ENTRIES else book_status(book)
        if status == "missing":
            removed.append(book)
        else:
            kept.append(book)
            if status == "unavailable":
                unavailable.append(book)
    for key in [k for k in memory if not k.startswith("__")]:
        if key in TEST_ENTRIES or (key not in kept and book_status(key) == "missing"):
            memory.pop(key, None)
            if key not in removed:
                removed.append(key)
    memory["__library__"] = kept
    if memory.get("__current__") not in kept:
        memory["__current__"] = kept[0] if kept else None
    summary.append(f"  bibliothèque : {len(kept)} livre(s) gardé(s), {len(removed)} retiré(s)")
    for book in removed:
        summary.append(f"    - retiré (fichier supprimé ou test) : {book}")
    if unavailable:
        summary.append(f"    {len(unavailable)} livre(s) sur un lecteur débranché, conservés"
                       " (ils s'afficheront comme « indisponibles »)")
    return memory


def run_migration(candidates: dict[str, list[Path]] | None = None, force: bool = False) -> list[str]:
    """Perform the migration if needed and return the summary lines."""
    if not force and not needs_migration():
        return []
    paths.ensure_user_dirs()
    sources = find_sources(candidates or default_legacy_sources())
    summary = [f"Migration du {datetime.now():%d/%m/%Y à %H:%M}"]
    if not sources:
        summary.append("  aucune ancienne version trouvée : démarrage avec des réglages neufs")
        _finish(summary, sources)
        return summary
    for label, folder in sources.items():
        summary.append(f"  source {label} : {folder}")
    backup_dir = _backup(sources, summary)

    resolve = make_voice_resolver(sources.values(), summary)
    configs = {label: read_json(folder / "laplume_config.json", {}) for label, folder in sources.items()}
    merged_cfg = merge_configs(configs.get("recente", {}), configs.get("setup", {}), resolve)

    memories = []
    for folder in sources.values():
        mem_file = folder / "liseuse_memoire.json"
        if mem_file.exists():
            memories.append((read_json(mem_file, {}), mem_file.stat().st_mtime))
    merged_mem = _clean_library(merge_memories(memories), summary)

    choices: dict = {}
    for folder in sources.values():
        for book, chars in extract_character_choices(read_json(folder / "voice_profiles.json", {})).items():
            choices.setdefault(book, {}).update(chars)
    for book, chars in choices.items():
        merged_cfg.setdefault("book_meta", {}).setdefault(book, {})["character_voices"] = chars
    summary.append(f"  voix par personnage reprises : {sum(len(c) for c in choices.values())}"
                   " (les profils automatiques ne sont pas des choix et repartent en « Automatique »)")

    removed_meta = [b for b in merged_cfg.get("book_meta", {})
                    if b in TEST_ENTRIES or book_status(b) == "missing"]
    for book in removed_meta:
        merged_cfg["book_meta"].pop(book, None)
    if removed_meta:
        summary.append(f"  fiches de livres supprimés retirées : {len(removed_meta)} (gardées dans les .bak)")

    cfg = with_defaults(merged_cfg)
    summary.append(f"  thème : {cfg['theme']} · voix principale : {cfg.get('selected_voice') or '(aucune)'}")
    write_json_atomic(paths.CONFIG_FILE, cfg)
    write_json_atomic(paths.MEMORY_FILE, merged_mem)
    summary.append(f"  sauvegardes : {backup_dir}")
    _finish(summary, sources)
    return summary


def _finish(summary: list[str], sources: dict[str, Path]) -> None:
    """Write the marker file and append the summary to migration.log."""
    paths.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    with paths.MIGRATION_LOG_FILE.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(summary) + "\n\n")
    write_json_atomic(paths.MIGRATION_MARKER, {
        "date": time.time(),
        "sources": {k: str(v) for k, v in sources.items()},
    })
    for line in summary:
        log.info(line)


def summary_text() -> str:
    """Last migration summary as text (for the about box / step-1 window)."""
    try:
        return paths.MIGRATION_LOG_FILE.read_text(encoding="utf-8").strip().split("\n\n")[-1]
    except OSError:
        return ""


if __name__ == "__main__":  # manual run: python -m laplume.storage.migration
    print(json.dumps(run_migration(), ensure_ascii=False, indent=2) if needs_migration()
          else "Migration déjà faite :\n" + summary_text())
