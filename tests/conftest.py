"""Shared pytest setup: every test gets its own temporary %APPDATA% folder."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def user_dir(tmp_path, monkeypatch):
    """Point LAPLUME_USER_DIR to a temp folder and reload the storage modules."""
    monkeypatch.setenv("LAPLUME_USER_DIR", str(tmp_path / "appdata"))
    from laplume.storage import paths
    importlib.reload(paths)
    import laplume.storage.config as config
    import laplume.storage.library as library
    import laplume.storage.migration_rules as rules
    import laplume.storage.migration as migration
    for module in (config, library, rules, migration):
        importlib.reload(module)
    paths.ensure_user_dirs()
    return paths.USER_DIR
