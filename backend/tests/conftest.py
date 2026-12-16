"""Point the library at a throwaway directory before the app is imported."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_ROOT = Path(tempfile.mkdtemp(prefix="videoalbum-test-"))
os.environ["VIDEOALBUM_DATA"] = str(_ROOT)
os.environ["VIDEOALBUM_SKIP_QSV"] = "1"
os.environ["VIDEOALBUM_NO_VISION_AUTO"] = "1"
os.environ["VIDEOALBUM_WRITER_MODEL"] = "gemma3:270m"

_WINGET = Path(
    r"C:\Users\pksin\AppData\Local\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-9.1-full_build\bin"
)
if shutil.which("ffmpeg") is None and _WINGET.is_dir():
    os.environ["PATH"] = str(_WINGET) + os.pathsep + os.environ.get("PATH", "")
