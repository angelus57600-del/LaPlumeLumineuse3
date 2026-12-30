"""Internal auto-updater backed by GitHub Releases.

Checks ``https://api.github.com/repos/<GITHUB_REPO>/releases/latest`` in a
background thread. When a newer tag (e.g. ``v3.1.0``) provides an ``.exe``
installer asset, downloads it to %TEMP% and launches it so Inno Setup updates
the installation in place while keeping %APPDATA%\\LaPlumeLumineuse intact.
"""
from __future__ import annotations

import json
import logging
import re
import platform
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from laplume import APP_VERSION, GITHUB_REPO

log = logging.getLogger(__name__)


@dataclass
class ReleaseInfo:
    """Metadata of a GitHub release."""

    version: str
    notes: str
    download_url: str
    asset_name: str


def parse_version(tag: str) -> tuple[int, ...]:
    """'v3.1.2' -> (3, 1, 2)."""
    parts = [int(x) for x in re.findall(r"\d+", tag or "")]
    return tuple(parts) or (0,)


def is_newer(latest: str, current: str = APP_VERSION) -> bool:
    """True when *latest* is strictly greater than *current*."""
    a, b = parse_version(latest), parse_version(current)
    length = max(len(a), len(b))
    return a + (0,) * (length - len(a)) > b + (0,) * (length - len(b))


def _matching_asset(assets: list[dict]) -> dict | None:
    """Pick the release asset matching the current OS (Windows .exe, macOS .zip, Linux .tar.gz)."""
    if sys.platform == "win32":
        suffixes = (".exe",)
    elif sys.platform == "darwin":
        chip = "applesilicon" if platform.machine() == "arm64" else "intel"
        suffixes = (f"macos-{chip}.zip",)
    else:
        suffixes = ("linux-x86_64.tar.gz", ".appimage", ".tar.gz")
    for suffix in suffixes:
        found = next((a for a in assets if str(a.get("name", "")).lower().endswith(suffix)), None)
        if found and found.get("browser_download_url"):
            return found
    return None


def check_latest_release(repo: str = GITHUB_REPO) -> ReleaseInfo | None:
    """Query GitHub API for the latest release; returns None if not configured or up to date."""
    repo = (repo or "").strip().strip("/")
    if not repo or "/" not in repo:
        return None
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                             "User-Agent": f"LaPlumeLumineuse/{APP_VERSION}"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    tag = str(data.get("tag_name", "")).lstrip("vV")
    if not tag or not is_newer(tag, APP_VERSION):
        return None
    asset = _matching_asset(data.get("assets") or [])
    if not asset:
        return None
    return ReleaseInfo(
        version=tag,
        notes=str(data.get("body", "")).strip(),
        download_url=str(asset["browser_download_url"]),
        asset_name=str(asset["name"]),
    )


class UpdateChecker(QThread):
    """Background check for a newer GitHub release."""

    update_available = Signal(object)   # ReleaseInfo
    up_to_date = Signal()
    failed = Signal(str)

    def __init__(self, repo: str = GITHUB_REPO) -> None:
        super().__init__()
        self.repo = repo

    def run(self) -> None:
        if not (self.repo or "").strip():
            self.up_to_date.emit()
            return
        try:
            info = check_latest_release(self.repo)
            if info:
                self.update_available.emit(info)
            else:
                self.up_to_date.emit()
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            log.debug("Vérification de mise à jour ignorée : %s", exc)
            self.failed.emit(str(exc))


class UpdateDownloader(QThread):
    """Download the installer .exe into %TEMP% with progress updates."""

    progress = Signal(int)
    downloaded = Signal(str)
    failed = Signal(str)

    def __init__(self, info: ReleaseInfo) -> None:
        super().__init__()
        self.info = info
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        dest = Path(tempfile.gettempdir()) / self.info.asset_name
        part = dest.with_suffix(".part")
        try:
            req = urllib.request.Request(self.info.download_url,
                                         headers={"User-Agent": f"LaPlumeLumineuse/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as out:
                total = int(resp.headers.get("Content-Length", 0)) or 1
                done = 0
                while chunk := resp.read(65536):
                    if self._cancelled:
                        out.close()
                        part.unlink(missing_ok=True)
                        return
                    out.write(chunk)
                    done += len(chunk)
                    self.progress.emit(min(100, int(done / total * 100)))
            part.replace(dest)
            self.downloaded.emit(str(dest))
        except Exception as exc:
            part.unlink(missing_ok=True)
            self.failed.emit(f"Téléchargement impossible : {exc}")
