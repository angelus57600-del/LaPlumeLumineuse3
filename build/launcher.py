"""Tiny launcher compiled by PyInstaller into « La Plume Lumineuse.exe ».

It starts main.py with the embedded Python installed next to it, so that
optional engines (cloned voice) can later be installed into that Python.
"""
from __future__ import annotations

import ctypes
import subprocess
import sys
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000


def main() -> int:
    """Start the application and return immediately."""
    base = Path(sys.executable).resolve().parent
    pythonw = base / "python" / "pythonw.exe"
    script = base / "main.py"
    if not pythonw.exists() or not script.exists():
        ctypes.windll.user32.MessageBoxW(
            None, "Installation incomplète : réinstallez La Plume Lumineuse.", "La Plume Lumineuse", 0x10)
        return 1
    subprocess.Popen([str(pythonw), str(script), *sys.argv[1:]], cwd=str(base),
                     creationflags=CREATE_NO_WINDOW)
    return 0


if __name__ == "__main__":
    sys.exit(main())
