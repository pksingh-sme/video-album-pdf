"""Runtime paths and process settings. Media never lives in the source tree."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".mov",
    ".webm",
    ".avi",
    ".m4v",
    ".wmv",
    ".mpeg",
    ".mpg",
    ".m2ts",
    ".ts",
    ".flv",
    ".3gp",
}

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "target",
    ".build-tmp",
    ".npm-cache",
    "$recycle.bin",
    "thumbnails",
}

_WINGET_BIN = Path(
    r"C:\Users\pksin\AppData\Local\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-9.1-full_build\bin"
)


def data_dir() -> Path:
    raw = os.environ.get("VIDEOALBUM_DATA")
    if raw:
        path = Path(raw)
    elif Path("D:/").exists():
        path = Path(r"D:\VideoAlbumData")
    else:
        local = os.environ.get("LOCALAPPDATA") or str(Path.home())
        path = Path(local) / "VideoAlbum"
    path.mkdir(parents=True, exist_ok=True)
    (path / "thumbnails").mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return data_dir() / "videoalbum.sqlite3"


def tool_path(name: str) -> str | None:
    override = os.environ.get(f"VIDEOALBUM_{name.upper()}")
    if override and Path(override).is_file():
        return override
    found = shutil.which(name) or shutil.which(f"{name}.exe")
    if found:
        return found
    candidate = _WINGET_BIN / f"{name}.exe"
    if candidate.is_file():
        return str(candidate)
    return None


def skip_qsv() -> bool:
    return os.environ.get("VIDEOALBUM_SKIP_QSV", "").strip() in {"1", "true", "yes"}
