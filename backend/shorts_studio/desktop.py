"""Hand finished files to the user: a copy in their save folder (the Desktop by default) and opening or revealing
files with the operating system."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import Settings


def save_copy(settings: Settings, src: Path, name: str, *, unique: bool = True) -> Path | None:
    """Copy ``src`` into the save folder as ``name`` and return the copy's path. ``None`` when no save folder is set.

    With ``unique`` an existing file of that name is never replaced: the copy becomes "name (2).ext", "name (3).ext"...
    Without it the file is replaced (exports have a time stamp in the name, so that is only ever the same export).
    Raises OSError when the folder can't be created or written."""
    if settings.save_dir is None:
        return None
    folder = settings.save_dir
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = Path(name).stem, Path(name).suffix
    target = folder / name
    n = 2
    while unique and target.exists():
        target = folder / f"{stem} ({n}){suffix}"
        n += 1
    shutil.copy2(src, target)
    return target


def saved_render(settings: Settings, path: str) -> str | None:
    """Where the save-folder copy of an export is, if it is still there."""
    if settings.save_dir is None:
        return None
    copy = settings.save_dir / Path(path).name
    return str(copy) if copy.is_file() else None


def open_with_os(path: Path, *, reveal: bool) -> None:
    """Open ``path`` in its default app, or with ``reveal`` select it in Finder / Explorer."""
    if sys.platform == "win32":
        if reveal:
            subprocess.Popen(["explorer", f"/select,{path}"])
        else:
            os.startfile(str(path))  # noqa: S606 - callers pass a file the app wrote
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if reveal else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])
