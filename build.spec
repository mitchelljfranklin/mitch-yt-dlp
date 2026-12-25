# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for Mitch-yt-dlp.

Builds a single-window (no console) .exe that bundles:
- The pywebview UI (HTML, CSS, JavaScript, and logo under src/web)
- yt-dlp and its default extras (EJS solver scripts, mutagen, requests, ...)
- A Deno runtime for YouTube JavaScript challenge solving
- ffmpeg.exe + ffprobe.exe (required; run setup_ffmpeg.py first)

Usage (from the repository root):
    python -m PyInstaller build.spec

Output:
    dist/Mitch-yt-dlp.exe
"""

import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

WEB_ASSETS_DIRECTORY = os.path.join("src", "web")
WEB_ASSETS_DESTINATION = "web"
REQUIRED_WEB_FILES = ("index.html", "styles.css", "app.js", "logo.png")
ICON_PATH = "icon.ico"
DENO_DESTINATION = "deno"

# ---------------------------------------------------------------------------
# Validate required build inputs and collect bundled resources
# ---------------------------------------------------------------------------

path_to_ffmpeg = os.path.join("bin", "ffmpeg.exe")
path_to_ffprobe = os.path.join("bin", "ffprobe.exe")

missing_resources = [
    path
    for path in (path_to_ffmpeg, path_to_ffprobe, ICON_PATH)
    if not os.path.exists(path)
]
missing_resources += [
    os.path.join(WEB_ASSETS_DIRECTORY, file_name)
    for file_name in REQUIRED_WEB_FILES
    if not os.path.exists(os.path.join(WEB_ASSETS_DIRECTORY, file_name))
]
if missing_resources:
    raise SystemExit(
        "Missing build resources: "
        + ", ".join(missing_resources)
        + "\nRun 'python setup_ffmpeg.py' first and make sure the web assets and icon.ico exist."
    )

bundled_binaries = [
    (path_to_ffmpeg, "bin"),
    (path_to_ffprobe, "bin"),
]
bundled_data_files = [
    (WEB_ASSETS_DIRECTORY, WEB_ASSETS_DESTINATION),
]

# yt-dlp loads its built-in YouTube EJS vendor scripts as package data, and
# the default extras ship the actual yt-dlp-ejs solver scripts.  Collect both
# explicitly so the frozen EXE can solve YouTube JavaScript challenges.
bundled_data_files += collect_data_files(
    "yt_dlp",
    includes=["extractor/youtube/jsc/_builtin/vendor/*.js"],
)

# Bundle the Deno runtime so YouTube extraction works without a system Node or
# Deno installation.  The deno PyPI package puts deno.exe in the Scripts dir.
try:
    from deno import find_deno_bin

    deno_binary_path = find_deno_bin()
except Exception as deno_error:  # pragma: no cover - exercised by the build
    raise SystemExit(
        "Missing Deno runtime. Run 'pip install -r requirements.txt' first."
    ) from deno_error
if not os.path.isfile(deno_binary_path):
    raise SystemExit(
        f"Deno runtime not found at {deno_binary_path}. "
        "Run 'pip install -r requirements.txt' first."
    )
bundled_binaries.append((deno_binary_path, DENO_DESTINATION))

# ---------------------------------------------------------------------------
# Hidden imports (plugins and dynamically loaded modules)
# ---------------------------------------------------------------------------

hidden_imports = [
    "yt_dlp",
    "yt_dlp.extractor",
    "yt_dlp.downloader",
    "yt_dlp.postprocessor",
]
hidden_imports += collect_submodules("yt_dlp")

# pywebview imports its platform backend inside a function, so make the
# Windows backend explicit for PyInstaller's module graph.
hidden_imports += [
    "webview",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "webview.platforms.win32",
]

# ---------------------------------------------------------------------------
# Analysis - resolve all imports and dependencies
# ---------------------------------------------------------------------------

analysis = Analysis(
    ["src/main.py"],
    pathex=["src"],
    binaries=bundled_binaries,
    datas=bundled_data_files,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)

# ---------------------------------------------------------------------------
# Package into a single executable
# ---------------------------------------------------------------------------

python_archive = PYZ(analysis.pure, analysis.zipped_data, cipher=None)

executable = EXE(
    python_archive,
    analysis.scripts,
    analysis.binaries,
    analysis.zipfiles,
    analysis.datas,
    [],
    name="Mitch-yt-dlp",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX-compressed executables are a common source of antivirus false
    # positives; the size saving is not worth the support burden.
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # GUI app, no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON_PATH,
)
