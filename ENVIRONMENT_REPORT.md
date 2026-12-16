# Environment Report — Video Album

## Update 2026-12-15, resume

The gate cleared. `D:` had 20.851 GB free and the MSVC linker test from the first report was still valid, so implementation proceeded. No second toolchain was installed.

## Original report

Date: 2026-12-15  
Host: Windows 11 Pro 10.0.26300, 64-bit  
Project directory: `D:\project\VideoAlbum` (empty; no application source)

## Verdict

Implementation is stopped. No packages were installed, no models were downloaded, and no application source was created.

| Gate | Required | Measured | Result |
| --- | --- | --- | --- |
| Free space on D: | at least 20 GB | **17.763 GB** (19,073,196,032 bytes) | **Fail** |
| MSVC linker + Windows SDK | installed and able to link | Linker 14.50.35729.0, SDK 10.0.26100.0, compile-and-link test exit 0 | **Pass** |

D: must gain **2.237 GB** (2,401,640,448 bytes) before work can continue. A practical target is **25 GB free on D:** and **15 GB free on C:** so the first Tauri compile has room for the Rust `target` directory and linker temporary files.

## Disk

| Drive | Size | Free |
| --- | --- | --- |
| C: | 242.88 GB | **6.267 GB** (6,729,256,960 bytes) |
| D: | 232.80 GB | **17.763 GB** (19,073,196,032 bytes) |

C: is not the written gate, and it is tight for a first Rust build. Caches already on C: (measured, not deleted):

| Path | Size | Safe to delete as a cache |
| --- | --- | --- |
| `%LOCALAPPDATA%\npm-cache` | 2.83 GB | Yes, `npm cache clean --force` |
| `%LOCALAPPDATA%\pip` | 1.45 GB | Yes, pip cache only |
| `%LOCALAPPDATA%\Temp` | 0.97 GB | Yes, when apps are closed |
| `%USERPROFILE%\.rustup` | 1.31 GB | No. This is the Rust toolchain. |
| `%USERPROFILE%\.cargo` | 0.51 GB | No, except `registry\cache` if a later build needs room. |

### Commands to free D:

Run these yourself. They only report size or empty the D: recycle bin. They do not delete projects, Python, Node, Rust, or FFmpeg.

```powershell
Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='D:'" |
  Select-Object @{N='FreeGB';E={[math]::Round($_.FreeSpace/1GB,3)}}

Get-ChildItem D:\ -Force -Directory | ForEach-Object {
  $sum = (Get-ChildItem $_.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
    Measure-Object Length -Sum).Sum
  [PSCustomObject]@{ UsedGB = [math]::Round($sum/1GB, 2); Path = $_.FullName }
} | Sort-Object UsedGB -Descending | Select-Object -First 25 | Format-Table -AutoSize

Clear-RecycleBin -DriveLetter D -Force
```

`UsedGB` is space consumed by that top-level folder, largest first. Remove or move something you choose until D: shows at least 20.000 GB free. Re-run the first command to confirm.

### Optional commands to free C: without uninstalling toolchains

```powershell
npm cache clean --force
py -3.12 -m pip cache purge
```

Empty `%LOCALAPPDATA%\Temp` only while Cursor, browsers, and installers are closed. Do not delete `%USERPROFILE%\.rustup`, `%USERPROFILE%\.cargo\bin`, Node, Python, or the Visual Studio Build Tools directory.

## Hardware (matches the target machine)

- CPU: Intel Core i7-8565U, 4 cores / 8 threads
- GPUs: NVIDIA GeForce MX130 (2 GB, driver 32.0.15.8195), Intel UHD Graphics 620 (driver 31.0.101.2134)
- WebView2 Runtime: 159.0.4402.55

## Toolchain inventory

These installs were found and left unchanged.

| Tool | Status | Location / version |
| --- | --- | --- |
| Node.js | On process PATH | v24.15.0 |
| npm | On process PATH | 11.12.1 |
| Git | On process PATH | 2.53.0.windows.1 |
| Python 3.12 | Installed, not the default `python` | 3.12.10 at `C:\Users\pksin\AppData\Local\Programs\Python\Python312\python.exe` |
| Python 3.14 | Default `python` / `py` | 3.14.4. Do not use this for the app. |
| Conda / Miniconda | Not installed | — |
| Project virtualenv | None | `D:\project\VideoAlbum` has no `pyvenv.cfg` |
| Rust | Installed, on the **user** PATH | rustc 1.100.1, cargo 1.100.1, host `x86_64-pc-windows-msvc` at `%USERPROFILE%\.cargo\bin` |
| rustup toolchain | Installed | `stable-x86_64-pc-windows-msvc` (default) |
| FFmpeg | Installed, on the **user** PATH | 9.1-full_build at the WinGet package path below |
| FFprobe | Same directory as FFmpeg | 9.1-full_build |
| Ollama | On process PATH | 0.40.22. Local model: `gemma3:270m` (291 MB) only |
| Visual Studio Build Tools 2026 | Installed, complete | 18.5.11709.299 at `C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools` |
| MSVC | Installed | Toolsets `14.50.35717` and `14.51.36223` |
| Windows SDK | Installed | Include/Lib for `10.0.22621.0` and `10.0.26100.0`; `kernel32.lib`, `windows.h`, and `rc.exe` exist for 10.0.26100.0 |

FFmpeg bin directory (already on the user PATH):

```text
C:\Users\pksin\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin
```

`ffmpeg -hwaccels` lists `qsv`, `d3d11va`, `dxva2`, `cuda`, `vulkan`, `d3d12va`, `opencl`, `amf`, and `vaapi`. No encode test was run. Intel Quick Sync stays optional until a later, successful encode test.

This agent process did not inherit the user PATH entries for Cargo and FFmpeg. The user PATH already contains both. No PATH edit is required. Later builds in this environment should prepend the user PATH or call the executables by absolute path.

## MSVC proof

`link.exe` and `cl.exe` are not on the default PATH. They work after the Build Tools environment script.

```text
C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Tools\MSVC\14.50.35717\bin\Hostx64\x64\link.exe
Microsoft (R) Incremental Linker Version 14.50.35729.0
```

```text
C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat
```

A temporary C file was compiled with `cl` through `vcvars64.bat`, linked against the Windows SDK, and the resulting program exited 0. The object file was removed from `D:\project\VideoAlbum`. Do not reinstall Build Tools or the Windows SDK.

Re-check command, for a normal desktop terminal:

```bat
call "C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
where link
where cl
link
```

Expected: `where` prints a `Hostx64\x64` path, and `link` prints the Microsoft Incremental Linker banner.

## Python environment to reuse later

Create the app virtualenv from the existing 3.12 install. Do not upgrade, repair, or replace Python 3.12 or 3.14.

```powershell
& "C:\Users\pksin\AppData\Local\Programs\Python\Python312\python.exe" -m venv "D:\project\VideoAlbum\backend\.venv"
& "D:\project\VideoAlbum\backend\.venv\Scripts\python.exe" -m pip install -U pip
```

Run that only after D: is at or above 20 GB free. OpenCV, Pillow, FastAPI, and SQLAlchemy belong in that virtualenv, not in the system Python.

## Ollama

Leave the installed `gemma3:270m` model in place. Do not `ollama pull` anything until D: and C: have the headroom above. Video understanding needs a vision-capable model; `gemma3:270m` is not that. The app can ship with AI features disabled until a local vision model is chosen.

## What happens after the gate passes

1. Re-measure C: and D:.
2. Confirm `link.exe` still runs via `vcvars64.bat`.
3. Create the Tauri 2 + React + TypeScript + Vite app on D:, with the Python 3.12 virtualenv under `backend\.venv`.
4. Keep Cargo build output on D:. If C: is still under about 12 GB free, set `TEMP` and `TMP` for that build session to a directory on D:.
5. Call FFmpeg and FFprobe by the WinGet path above when the process PATH does not contain them.
6. Do not download vision models, do not install a second toolchain, and do not put personal media in the repository.

## Missing prerequisites

One prerequisite is missing: free space on D:.

No install command is required for MSVC, the Windows SDK, Rust, FFmpeg, Node.js, Python 3.12, WebView2, or Ollama. Installing them again would spend the disk space this gate is protecting.
